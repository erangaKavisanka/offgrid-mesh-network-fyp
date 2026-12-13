"""tasks.py helpers that do not need Docker or AWS."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("tasks", Path(__file__).parents[2] / "tasks.py")
tasks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tasks)


def test_env_file_gets_passwords_once_and_keeps_existing_values(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nINGEST_DB_PASSWORD=keep-me\nOTHER=x\n")
    first = tasks.ensure_env(env_file)
    assert first["INGEST_DB_PASSWORD"] == "keep-me" and first["OTHER"] == "x"
    assert all(len(first[k]) == 32 for k in tasks.PASSWORD_KEYS if k != "INGEST_DB_PASSWORD")
    assert tasks.ensure_env(env_file) == first                 # second call changes nothing
    assert env_file.stat().st_mode & 0o077 == 0


def test_app_settings_from_stack_outputs():
    class FakeCloudFormation:
        def describe_stacks(self, StackName):
            assert StackName == "EcoLinkCloud"
            return {"Stacks": [{"Outputs": [
                {"OutputKey": "Region", "OutputValue": "ap-south-1"},
                {"OutputKey": "IdentityPoolId", "OutputValue": "ap-south-1:pool"},
                {"OutputKey": "PhoneRoleArn", "OutputValue": "arn:aws:iam::1:role/phone"}]}]}

    outputs = tasks.stack_outputs(FakeCloudFormation())
    assert tasks.app_settings(outputs, "abc-ats.iot.ap-south-1.amazonaws.com") == {
        "ECOLINK_AWS_REGION": "ap-south-1",
        "ECOLINK_IOT_ENDPOINT": "abc-ats.iot.ap-south-1.amazonaws.com",
        "ECOLINK_IDENTITY_POOL_ID": "ap-south-1:pool",
        "ECOLINK_PHONE_ROLE_ARN": "arn:aws:iam::1:role/phone"}
