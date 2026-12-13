"""Ack Lambda: publishes the ingest Lambda's result to the phone.

It is the ingest Lambda's "on success" destination, so it runs only after the
database commit. It runs outside the VPC, so it can reach AWS IoT Core without a
NAT gateway or VPC endpoint. boto3 is provided by the Lambda runtime.
"""

import json
from functools import cache

import boto3


@cache
def _iot_data():
    endpoint = boto3.client("iot").describe_endpoint(endpointType="iot:Data-ATS")["endpointAddress"]
    return boto3.client("iot-data", endpoint_url=f"https://{endpoint}")


def lambda_handler(event: dict, context) -> None:
    reply = event.get("responsePayload")
    if not reply:            # the ingest Lambda had nothing to answer
        return
    _iot_data().publish(topic=reply["topic"], qos=1, payload=json.dumps(reply["ack"]).encode())
