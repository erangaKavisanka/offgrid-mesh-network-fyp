"""The whole EcoLink cloud as one CDK stack.

    phone --MQTT/WebSocket, Cognito guest credentials--> AWS IoT Core
      --topic rule--> ingest Lambda (in the VPC) --> MySQL on the host
      --on success--> ack Lambda (outside the VPC) --MQTT--> phone
    Grafana on the host reads MySQL.

- Phones use unauthenticated (guest) Cognito identities with the *basic* flow. The
  enhanced flow's built-in session policy does not allow any AWS IoT action.
- A phone may connect only as its own identity and use only its own two topics.
- The host has no inbound access except MySQL from the ingest Lambda; people reach it
  through SSM Session Manager. Its data volume is kept when the stack is deleted.
- No NAT gateway and no VPC endpoints: the ingest Lambda only needs MySQL, and the
  ack Lambda runs outside the VPC.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import jsii
from aws_cdk import (
    Aws,
    BundlingOptions,
    CfnOutput,
    DockerImage,
    Duration,
    ILocalBundling,
    RemovalPolicy,
    Size,
    Stack,
)
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_cognito as cognito
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_iam as iam
from aws_cdk import aws_iot as iot
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_destinations as destinations
from aws_cdk import aws_s3_assets as s3_assets
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_ssm as ssm
from constructs import Construct

CLOUD_DIR = Path(__file__).resolve().parents[2]
LAMBDA_DIR = CLOUD_DIR / "lambda"
HOST_DIR = CLOUD_DIR / "infra" / "host"
COMPOSE_VERSION = "v2.29.7"
CODE_PARAMETER = "/ecolink/host/code-url"
PHONE_TOPICS = "ecolink/v1/phone"
COGNITO_SUB = "${cognito-identity.amazonaws.com:sub}"   # IAM policy variable, not a CDK token

# Never upload these to the host.
HOST_ASSET_EXCLUDES = [".env", "*.csv", ".pytest_cache", "**/__pycache__", "*.egg-info",
                       "lambda/tests", "infra/cdk.out", "infra/tests", "infra/.venv"]
# Lambda's Python 3.13 runtime runs Amazon Linux 2023 (glibc 2.34) on ARM64.
LAMBDA_PIP_ARGS = ["--platform", "manylinux2014_aarch64", "--platform", "manylinux_2_28_aarch64",
                   "--platform", "manylinux_2_34_aarch64", "--implementation", "cp",
                   "--python-version", "3.13", "--only-binary=:all:", "--quiet",
                   "--no-warn-conflicts"]


@jsii.implements(ILocalBundling)
class _PipBundling:
    """Builds the Lambda bundle with local pip (ARM64 wheels), so Docker is not required."""

    def try_bundle(self, output_dir: str, options) -> bool:  # options: unused BundlingOptions
        subprocess.run([sys.executable, "-m", "pip", "install", "-r",
                        str(LAMBDA_DIR / "requirements-lambda.txt"), "--target", output_dir,
                        *LAMBDA_PIP_ARGS], check=True)
        shutil.copytree(LAMBDA_DIR / "ecolink_cloud", Path(output_dir) / "ecolink_cloud",
                        ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)
        return True


def lambda_code() -> lambda_.Code:
    return lambda_.Code.from_asset(str(LAMBDA_DIR), exclude=["tests", "**/__pycache__"], bundling=BundlingOptions(
        image=lambda_.Runtime.PYTHON_3_13.bundling_image,   # used only if local bundling fails
        command=["bash", "-c", "pip install -r requirements-lambda.txt -t /asset-output"
                               " && cp -r ecolink_cloud /asset-output/"],
        local=_PipBundling()))


class CloudStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, instance_type: str = "t4g.small",
                 data_volume_gib: int = 20, budget_email: str | None = None,
                 monthly_budget_usd: float = 10, code: lambda_.Code | None = None, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        arn = f"arn:{Aws.PARTITION}:iot:{Aws.REGION}:{Aws.ACCOUNT_ID}"

        # ------------------------------------------------------------ network
        vpc = ec2.Vpc(self, "Vpc", max_azs=1, nat_gateways=0, subnet_configuration=[
            ec2.SubnetConfiguration(name="public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24),
            ec2.SubnetConfiguration(name="lambda", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED,
                                    cidr_mask=24)])
        host_sg = ec2.SecurityGroup(self, "HostSecurityGroup", vpc=vpc, allow_all_outbound=True,
                                    description="EcoLink host: MySQL from the ingest Lambda only")
        lambda_sg = ec2.SecurityGroup(self, "IngestSecurityGroup", vpc=vpc, allow_all_outbound=True,
                                      description="EcoLink ingest Lambda")
        host_sg.add_ingress_rule(lambda_sg, ec2.Port.tcp(3306), "MySQL from the ingest Lambda")

        # ------------------------------------------------------------ host (MySQL + Grafana)
        db_secret = secretsmanager.Secret(
            self, "IngestDbPassword", secret_name="ecolink/ingest-db",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                exclude_punctuation=True, password_length=32))

        host_code = s3_assets.Asset(self, "HostCode", path=str(CLOUD_DIR), exclude=HOST_ASSET_EXCLUDES)
        ssm.StringParameter(self, "CodeUrl", parameter_name=CODE_PARAMETER,
                            string_value=host_code.s3_object_url)

        role = iam.Role(self, "HostRole", assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
                        managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name(
                            "AmazonSSMManagedInstanceCore")])
        host_code.grant_read(role)
        db_secret.grant_read(role)
        role.add_to_policy(iam.PolicyStatement(
            actions=["ssm:GetParameter"],
            resources=[f"arn:{Aws.PARTITION}:ssm:{Aws.REGION}:{Aws.ACCOUNT_ID}:parameter{CODE_PARAMETER}"]))

        subnet = vpc.public_subnets[0]
        data_volume = ec2.Volume(
            self, "DataVolume", availability_zone=subnet.availability_zone,
            size=Size.gibibytes(data_volume_gib), volume_type=ec2.EbsDeviceVolumeType.GP3,
            encrypted=True, removal_policy=RemovalPolicy.RETAIN)

        bootstrap = (HOST_DIR / "bootstrap.sh").read_text()
        for placeholder, value in {"@REGION@": Aws.REGION, "@VOLUME_ID@": data_volume.volume_id,
                                   "@CODE_PARAMETER@": CODE_PARAMETER,
                                   "@COMPOSE_VERSION@": COMPOSE_VERSION}.items():
            bootstrap = bootstrap.replace(placeholder, value)

        host = ec2.Instance(
            self, "Host", vpc=vpc, vpc_subnets=ec2.SubnetSelection(subnets=[subnet]),
            instance_type=ec2.InstanceType(instance_type),
            machine_image=ec2.MachineImage.latest_amazon_linux2023(cpu_type=ec2.AmazonLinuxCpuType.ARM_64),
            role=role, security_group=host_sg, user_data=ec2.UserData.custom(bootstrap),
            require_imdsv2=True, associate_public_ip_address=True,
            block_devices=[ec2.BlockDevice(device_name="/dev/xvda", volume=ec2.BlockDeviceVolume.ebs(
                16, volume_type=ec2.EbsDeviceVolumeType.GP3, encrypted=True))])
        host.node.add_dependency(db_secret)
        ec2.CfnVolumeAttachment(self, "DataVolumeAttachment", instance_id=host.instance_id,
                                volume_id=data_volume.volume_id, device="/dev/sdf")

        # ------------------------------------------------------------ Lambdas
        code = code or lambda_code()
        ack_fn = lambda_.Function(
            self, "AckFunction", runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64, code=code,
            handler="ecolink_cloud.ack.lambda_handler", timeout=Duration.seconds(10),
            description="Publishes the persisted/rejected ack to the phone")
        ack_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["iot:Publish"], resources=[f"{arn}:topic/{PHONE_TOPICS}/*/acks"]))
        ack_fn.add_to_role_policy(iam.PolicyStatement(actions=["iot:DescribeEndpoint"], resources=["*"]))

        ingest_fn = lambda_.Function(
            self, "IngestFunction", runtime=lambda_.Runtime.PYTHON_3_13,
            architecture=lambda_.Architecture.ARM_64, code=code,
            handler="ecolink_cloud.ingest.lambda_handler", timeout=Duration.seconds(15),
            memory_size=256, vpc=vpc, security_groups=[lambda_sg],
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            environment={
                "ECOLINK_DB_HOST": host.instance_private_ip,
                "ECOLINK_DB_USER": "ingest",
                "ECOLINK_DB_NAME": "ecolink",
                # Resolved by CloudFormation at deploy time; visible to anyone who can read
                # the function's configuration. Acceptable for this prototype (see README).
                "ECOLINK_DB_PASSWORD": db_secret.secret_value.unsafe_unwrap(),
            },
            retry_attempts=2, max_event_age=Duration.hours(1),
            on_success=destinations.LambdaDestination(ack_fn, response_only=False),
            description="Stores one phone upload in MySQL")

        rule = iot.CfnTopicRule(self, "PhoneSyncRule", rule_name="ecolink_phone_sync",
                                topic_rule_payload=iot.CfnTopicRule.TopicRulePayloadProperty(
            sql=f"SELECT *, topic(4) AS client_id FROM '{PHONE_TOPICS}/+/sync'",
            aws_iot_sql_version="2016-03-23", rule_disabled=False,
            actions=[iot.CfnTopicRule.ActionProperty(
                lambda_=iot.CfnTopicRule.LambdaActionProperty(function_arn=ingest_fn.function_arn))]))
        ingest_fn.add_permission("AllowIotRule", principal=iam.ServicePrincipal("iot.amazonaws.com"),
                                 source_arn=rule.attr_arn, source_account=Aws.ACCOUNT_ID)

        # ------------------------------------------------------------ phones (Cognito guests)
        pool = cognito.CfnIdentityPool(self, "PhoneIdentityPool", identity_pool_name="ecolink_phones",
                                       allow_unauthenticated_identities=True, allow_classic_flow=True)
        phone_role = iam.Role(self, "PhoneRole", assumed_by=iam.FederatedPrincipal(
            "cognito-identity.amazonaws.com",
            conditions={"StringEquals": {"cognito-identity.amazonaws.com:aud": pool.ref},
                        "ForAnyValue:StringLike": {"cognito-identity.amazonaws.com:amr": "unauthenticated"}},
            assume_role_action="sts:AssumeRoleWithWebIdentity"),
            description="EcoLink phones: own MQTT client ID and own topics only")
        phone_role.add_to_policy(iam.PolicyStatement(
            actions=["iot:Connect"], resources=[f"{arn}:client/{COGNITO_SUB}"]))
        phone_role.add_to_policy(iam.PolicyStatement(
            actions=["iot:Publish"], resources=[f"{arn}:topic/{PHONE_TOPICS}/{COGNITO_SUB}/sync"]))
        phone_role.add_to_policy(iam.PolicyStatement(
            actions=["iot:Subscribe"], resources=[f"{arn}:topicfilter/{PHONE_TOPICS}/{COGNITO_SUB}/acks"]))
        phone_role.add_to_policy(iam.PolicyStatement(
            actions=["iot:Receive"], resources=[f"{arn}:topic/{PHONE_TOPICS}/{COGNITO_SUB}/acks"]))
        cognito.CfnIdentityPoolRoleAttachment(self, "PhoneRoleAttachment", identity_pool_id=pool.ref,
                                              roles={"unauthenticated": phone_role.role_arn})

        # ------------------------------------------------------------ cost alert
        if budget_email:
            budgets.CfnBudget(self, "MonthlyBudget",
                budget=budgets.CfnBudget.BudgetDataProperty(
                    budget_name="ecolink-monthly", budget_type="COST", time_unit="MONTHLY",
                    budget_limit=budgets.CfnBudget.SpendProperty(amount=monthly_budget_usd, unit="USD")),
                notifications_with_subscribers=[
                    budgets.CfnBudget.NotificationWithSubscribersProperty(
                        notification=budgets.CfnBudget.NotificationProperty(
                            comparison_operator="GREATER_THAN", notification_type=kind,
                            threshold=threshold, threshold_type="PERCENTAGE"),
                        subscribers=[budgets.CfnBudget.SubscriberProperty(
                            address=budget_email, subscription_type="EMAIL")])
                    for kind, threshold in (("ACTUAL", 50), ("FORECASTED", 100))])

        # ------------------------------------------------------------ outputs
        CfnOutput(self, "Region", value=Aws.REGION)
        CfnOutput(self, "IdentityPoolId", value=pool.ref, description="App setting ECOLINK_IDENTITY_POOL_ID")
        CfnOutput(self, "PhoneRoleArn", value=phone_role.role_arn, description="App setting ECOLINK_PHONE_ROLE_ARN")
        CfnOutput(self, "InstanceId", value=host.instance_id)
        CfnOutput(self, "DataVolumeId", value=data_volume.volume_id,
                  description="Kept after `cdk destroy`; delete it yourself once data is exported")
        CfnOutput(self, "GrafanaTunnel", value=(
            f"aws ssm start-session --target {host.instance_id} "
            "--document-name AWS-StartPortForwardingSession --parameters portNumber=3000,localPortNumber=3000"))
        CfnOutput(self, "UpdateCommand", value=(
            f"aws ssm send-command --instance-ids {host.instance_id} "
            "--document-name AWS-RunShellScript --parameters commands=ecolink-update"))
