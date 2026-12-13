"""Template tests: synthesise the stack offline and check the properties that matter."""

import json
import sys
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk import aws_lambda as lambda_
from aws_cdk.assertions import Match, Template

INFRA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INFRA))

from ecolink_infra.cloud_stack import HOST_ASSET_EXCLUDES, LAMBDA_DIR, CloudStack  # noqa: E402

SUB = "${cognito-identity.amazonaws.com:sub}"


@pytest.fixture(scope="module")
def template():
    app = cdk.App()
    stack = CloudStack(app, "EcoLinkCloud", budget_email="me@example.com",
                       code=lambda_.Code.from_asset(str(LAMBDA_DIR)))   # no bundling in unit tests
    return Template.from_stack(stack)


def policy_text(template, role_prefix):
    policies = template.find_resources("AWS::IAM::Policy")
    return json.dumps({k: v for k, v in policies.items() if k.startswith(role_prefix)})


def test_iot_rule_feeds_the_ingest_lambda(template):
    template.has_resource_properties("AWS::IoT::TopicRule", {"TopicRulePayload": Match.object_like({
        "Sql": "SELECT *, topic(4) AS client_id FROM 'ecolink/v1/phone/+/sync'",
        "Actions": [{"Lambda": {"FunctionArn": Match.any_value()}}]})})
    template.has_resource_properties("AWS::Lambda::Permission", {
        "Principal": "iot.amazonaws.com", "SourceArn": Match.any_value()})


def test_ingest_lambda_acks_through_the_ack_lambda_only_on_success(template):
    template.has_resource_properties("AWS::Lambda::EventInvokeConfig", {
        "MaximumRetryAttempts": 2,
        "DestinationConfig": {"OnSuccess": {"Destination": Match.any_value()}}})
    template.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "ecolink_cloud.ingest.lambda_handler", "Runtime": "python3.13",
        "Architectures": ["arm64"], "VpcConfig": Match.any_value()})
    template.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "ecolink_cloud.ack.lambda_handler", "VpcConfig": Match.absent()})


def test_phones_get_guest_identities_with_the_basic_flow(template):
    template.has_resource_properties("AWS::Cognito::IdentityPool", {
        "AllowUnauthenticatedIdentities": True, "AllowClassicFlow": True})
    template.has_resource_properties("AWS::IAM::Role", {"AssumeRolePolicyDocument": Match.object_like({
        "Statement": [Match.object_like({"Action": "sts:AssumeRoleWithWebIdentity",
                                         "Principal": {"Federated": "cognito-identity.amazonaws.com"}})]})})


def test_phone_role_is_limited_to_its_own_client_id_and_topics(template):
    text = policy_text(template, "PhoneRole")
    for fragment in (f"client/{SUB}", f"topic/ecolink/v1/phone/{SUB}/sync",
                     f"topicfilter/ecolink/v1/phone/{SUB}/acks", f"topic/ecolink/v1/phone/{SUB}/acks"):
        assert fragment in text
    assert '"iot:*"' not in text and '"*"' not in text


def test_mysql_is_reachable_only_from_the_ingest_lambda(template):
    template.resource_count_is("AWS::EC2::SecurityGroupIngress", 1)
    template.has_resource_properties("AWS::EC2::SecurityGroupIngress", {
        "FromPort": 3306, "ToPort": 3306, "SourceSecurityGroupId": Match.any_value()})
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::EC2::VPCEndpoint", 0)


def test_host_hardening_and_retained_data(template):
    template.has_resource_properties("AWS::EC2::LaunchTemplate", {
        "LaunchTemplateData": Match.object_like({"MetadataOptions": {"HttpTokens": "required"}})})
    template.has_resource("AWS::EC2::Volume", {"DeletionPolicy": "Retain",
        "Properties": Match.object_like({"Encrypted": True})})
    user_data = json.dumps(template.find_resources("AWS::EC2::Instance"))
    assert "@VOLUME_ID@" not in user_data and "ecolink-update" in user_data


def test_db_password_is_generated_not_written(template):
    template.has_resource_properties("AWS::SecretsManager::Secret", {
        "Name": "ecolink/ingest-db", "GenerateSecretString": Match.object_like({"ExcludePunctuation": True})})
    text = json.dumps(template.to_json())
    assert "PRIVATE KEY" not in text


def test_outputs_for_the_app(template):
    outputs = template.to_json()["Outputs"]
    for name in ("IdentityPoolId", "PhoneRoleArn", "Region", "GrafanaTunnel", "InstanceId"):
        assert name in outputs


def test_budget_alert(template):
    template.has_resource_properties("AWS::Budgets::Budget", {
        "Budget": Match.object_like({"BudgetType": "COST", "TimeUnit": "MONTHLY"})})


def test_host_bundle_excludes_secrets_and_tests():
    for pattern in (".env", "lambda/tests", "infra/cdk.out"):
        assert pattern in HOST_ASSET_EXCLUDES
