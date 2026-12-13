# Claude Code prompt: real AWS uploader for the EcoLink app

Paste everything below the line into Claude Code, opened in the **Mobile-app** repository, with
the **offgrid-mesh-network-fyp** repository (which contains `cloud/` and `docs/`) checked out next
to it. Deploy the cloud first (`cloud/infra/README.md`) and confirm `phone_sim aws` reports
`20 persisted`, so that any failure is in the app, not the cloud.

---

You are working in the EcoLink Flutter app (this repository). Today `SyncService` uploads the
`sync_queue` through `SimulatedCloudGateway`. Replace it with a real AWS IoT Core uploader, and
add two size limits the radio protocol needs. Do not change the message, SOS or sync-queue
lifecycles, the database schema, or any UI behaviour beyond what is listed here.

## Read first

1. `../offgrid-mesh-network-fyp/cloud/README.md` — the upload and ack contract (authoritative).
2. `../offgrid-mesh-network-fyp/cloud/lambda/ecolink_cloud/phone_sim.py` — a tested Python
   reference for the whole flow: `aws_connection` (login and signing) and `run` (publish, wait for
   the ack, retry). Port its behaviour; do not invent a different flow.
3. `../offgrid-mesh-network-fyp/docs/protocol.md` §2.4 — text and note limits.
4. In this repo: `lib/features/synchronization/domain/sync_repository.dart` (`CloudGateway`),
   `lib/features/synchronization/domain/sync_item.dart`, `lib/data/services/sync_service.dart`,
   `lib/app/providers.dart` (sync wiring and triggers), `lib/data/services/messaging_service.dart`,
   `lib/data/services/sos_service.dart`, `docs/`.

## 1. `AwsIotCloudGateway implements CloudGateway`

**Configuration** through `--dart-define` (none of these are secrets, but do not hard-code them):
`ECOLINK_AWS_REGION`, `ECOLINK_IOT_ENDPOINT` (the `-ats` data endpoint),
`ECOLINK_IDENTITY_POOL_ID`, `ECOLINK_PHONE_ROLE_ARN`. If any is empty, keep using
`SimulatedCloudGateway` exactly as now, so builds without AWS behave as today.

**Login — Amazon Cognito guest identity, *basic* flow** (the enhanced flow's session policy allows
no AWS IoT actions, so it will not work). Plain HTTPS; do not add an AWS SDK:
1. `GetId` — POST `https://cognito-identity.<region>.amazonaws.com/`, headers
   `Content-Type: application/x-amz-json-1.1`, `X-Amz-Target: AWSCognitoIdentityService.GetId`,
   body `{"IdentityPoolId": ...}`. **Persist the returned `IdentityId`** in the local database or
   preferences and reuse it on every later start: it is the phone's MQTT client ID and its topic name.
2. `GetOpenIdToken` — same endpoint, target `AWSCognitoIdentityService.GetOpenIdToken`, body
   `{"IdentityId": ...}` → `Token`.
3. STS `AssumeRoleWithWebIdentity` — `https://sts.<region>.amazonaws.com/` with query
   `Action=AssumeRoleWithWebIdentity&Version=2011-06-15&RoleArn=...&RoleSessionName=ecolink-phone&WebIdentityToken=...`
   (no signing needed). Parse `AccessKeyId`, `SecretAccessKey`, `SessionToken`, `Expiration` from
   the XML. Refresh the credentials (steps 2–3) before they expire.

**Signing** — port `sigv4_websocket_path` from `phone_sim.py` exactly (service
`iotdevicegateway`, path `/mqtt`, `X-Amz-Expires=86400`, the session token appended **after**
the signature). Use the `crypto` package for SHA-256/HMAC if it is not already available. It must
reproduce this vector, which the Python implementation produces and which matches botocore:

```
endpoint  a1b2c3d4e5f6g7-ats.iot.ap-south-1.amazonaws.com
region    ap-south-1
key       ASIAEXAMPLEKEY123456
secret    wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY
token     IQoJb3JpZ2luX2VjEXAMPLE/token+with=chars
time      2026-12-13T07:00:00Z
expected  /mqtt?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=ASIAEXAMPLEKEY123456%2F20261213%2Fap-south-1%2Fiotdevicegateway%2Faws4_request&X-Amz-Date=20261213T070000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host&X-Amz-Signature=622532f49ab1e4a2d4ea98b108e9009459df208b4e05a1314974f11458712294&X-Amz-Security-Token=IQoJb3JpZ2luX2VjEXAMPLE%2Ftoken%2Bwith%3Dchars
```

**MQTT** — use the `mqtt_client` package (check the current version on pub.dev and that it
supports secure WebSocket with the `mqtt` subprotocol before adding it). Connect to
`wss://<endpoint><signed path>` on port 443 with client ID = `IdentityId`, keep-alive 30 s, clean
session. Subscribe to `ecolink/v1/phone/<IdentityId>/acks` at QoS 1. Keep one connection and
reconnect (with fresh signing) when it drops.

**`push(SyncItem item)`** — publish to `ecolink/v1/phone/<IdentityId>/sync` at QoS 1:

```json
{"v": 1, "key": item.idempotencyKey, "entity": item.entityType.name, "op": item.operation.name,
 "node_id": <this phone's node ID>, "queued_at": item.createdAt (UTC ISO-8601 with Z),
 "sent_at": now (UTC ISO-8601 with Z), "attempt": item.retryCount + 1,
 "data": jsonDecode(item.payload)}
```

Then wait (up to 15 s) for an ack whose `key` equals `item.idempotencyKey`:
- `status: "persisted"` → return normally (any `result`: `stored`, `duplicate`, `updated`, `unchanged`).
- `status: "rejected"` → throw `SyncException('Rejected by cloud: <reason>')`.
- timeout, connection failure, login failure → throw `SyncException` with a clear message.

MQTT PUBACK alone must **never** count as success. `isSimulated` is `false`.

## 2. Sync triggers with a real uploader

Keep today's "Simulate Internet" behaviour only when the simulated uploader is in use, and hide
that toggle otherwise. With the real uploader, call `syncNow()` when the app starts or resumes,
when new items are queued (existing trigger), when network connectivity returns (use
`connectivity_plus` if it is compatible with this Flutter version), and every 60 s while items are
outstanding. Rely on `SyncService`'s existing backoff for failures; do not add another retry loop.

## 3. Size limits needed by the radio protocol

- TEXT body at most **160 UTF-8 bytes**; SOS note at most **60 UTF-8 bytes**. Add constants next
  to `maxMessageBytes`, enforce them in `MessagingService.send` / `SosService` before anything is
  stored (same error style as the existing 512-byte check), and show the remaining bytes in the
  message composer (Sinhala and Tamil characters take 3 bytes each).

## 4. Tests (no network in tests)

- The SigV4 vector above.
- The upload JSON built from a `SyncItem` (all fields, UTC with `Z`, `data` is an object not a string).
- `push`: persisted → success; rejected → `SyncException` with the reason; no ack → timeout
  `SyncException`; acks for other keys are ignored. Use a fake MQTT layer behind a small interface.
- Missing configuration → the simulated uploader is used and the UI still says SIMULATED.
- Identity ID is created once and reused after a restart.
- The 160-byte and 60-byte limits, including a Sinhala example.

## 5. Docs

Update `README.md` (setup with the four `--dart-define` values; "Cloud upload" row no longer
simulated when configured), `docs/architecture.md`, `docs/protocol.md` (limits),
`docs/testing.md` (new tests and the exact result of the run).

## 6. Verify, then stop

Run `dart format .`, `flutter analyze` and `flutter test`; fix anything you introduced. Report
what changed, the exact test results, and what remains unverified (real AWS, a real phone).
Do **not** commit or push — I will review and commit myself.

Manual check afterwards (by me): `flutter run` on an Android phone with the four
`--dart-define` values, send a message with mobile data on, confirm the sync screen shows it
synced and the row appears in Grafana.
