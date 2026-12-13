"""CDK app for the EcoLink cloud. Settings are in cdk.json ("context"); see README.md."""

import aws_cdk as cdk

from ecolink_infra.cloud_stack import CloudStack

app = cdk.App()
context = app.node.try_get_context

stack = CloudStack(app, "EcoLinkCloud", instance_type=context("host_instance_type"),
                   budget_email=context("budget_email") or None,
                   monthly_budget_usd=float(context("monthly_budget_usd")))
cdk.Tags.of(stack).add("project", "ecolink")
app.synth()
