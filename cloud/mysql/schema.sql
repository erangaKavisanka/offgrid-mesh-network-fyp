-- EcoLink cloud schema, version 3 (phone uploads: messages, SOS, locations, node status).
-- Target: MySQL 8.x. Also runs on MariaDB 10.11 (used for the automated tests).
-- All DATETIME columns hold UTC; the ingestion code sets time_zone = '+00:00'.

-- Messages, one row per message ID. The sender's phone uploads the text and its delivery
-- status; the receiver's phone uploads only metadata (when it arrived). Both merge into one row.
CREATE TABLE IF NOT EXISTS messages (
    id                CHAR(36)      NOT NULL,             -- the app's message UUID
    sender            VARCHAR(32)   NOT NULL,
    recipient         VARCHAR(32)   NOT NULL,             -- node ID or BROADCAST
    body              TEXT          NULL,                 -- from the sender's upload only
    status            ENUM('local', 'queued', 'sentToGateway', 'delivered', 'failed') NULL,  -- sender's view
    created_at        DATETIME(3)   NULL,                 -- sending phone's clock
    received_at       DATETIME(3)   NULL,                 -- receiving phone's clock
    lat               DECIMAL(9, 7)  NULL,
    lon               DECIMAL(10, 7) NULL,
    uploaded_by       VARCHAR(32)   NOT NULL,             -- node ID of the first phone to upload it
    first_received_at DATETIME(3)   NOT NULL,             -- cloud clock
    updated_at        DATETIME(3)   NOT NULL,             -- cloud clock, last change
    PRIMARY KEY (id),
    KEY idx_messages_sender (sender, created_at),
    KEY idx_messages_received (first_received_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- SOS events, one row per SOS ID. Any phone that heard the SOS may upload it,
-- so the status only ever moves forward, and resolved/cancelled is final.
CREATE TABLE IF NOT EXISTS sos_events (
    id                CHAR(36)      NOT NULL,
    source            VARCHAR(32)   NOT NULL,             -- node that raised it
    status            ENUM('triggered', 'failed', 'sentToGateway', 'acknowledged',
                           'propagated', 'resolved', 'cancelled') NOT NULL,
    created_at        DATETIME(3)   NULL,                 -- source phone's clock; NULL if untrusted
    lat               DECIMAL(9, 7)  NULL,
    lon               DECIMAL(10, 7) NULL,
    accuracy_m        DECIMAL(8, 2) NULL,
    note              VARCHAR(500)  NULL,
    simulated         BOOLEAN       NOT NULL,             -- produced by the app's simulator
    first_reported_by VARCHAR(32)   NOT NULL,             -- node ID of the first phone to upload it
    first_received_at DATETIME(3)   NOT NULL,             -- cloud clock
    status_updated_at DATETIME(3)   NOT NULL,             -- cloud clock, last status change
    closed_at         DATETIME(3)   NULL,                 -- cloud clock, when resolved/cancelled arrived
    PRIMARY KEY (id),
    KEY idx_sos_status (status, simulated),
    KEY idx_sos_source (source, created_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- Positions a phone saved for itself (location history).
CREATE TABLE IF NOT EXISTS locations (
    id                CHAR(36)      NOT NULL,
    node_id           VARCHAR(32)   NOT NULL,             -- the phone that recorded it
    lat               DECIMAL(9, 7)  NOT NULL,
    lon               DECIMAL(10, 7) NOT NULL,
    accuracy_m        DECIMAL(8, 2) NULL,
    altitude_m        DECIMAL(8, 2) NULL,
    recorded_at       DATETIME(3)   NOT NULL,             -- phone clock
    first_received_at DATETIME(3)   NOT NULL,             -- cloud clock
    PRIMARY KEY (id),
    KEY idx_locations_node (node_id, recorded_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- Latest known status of each node, as reported by any phone (newest report wins).
CREATE TABLE IF NOT EXISTS node_status (
    node_id           VARCHAR(32)   NOT NULL,
    name              VARCHAR(100)  NULL,
    role              ENUM('gateway', 'relay', 'traveller') NULL,
    status            VARCHAR(32)   NULL,
    battery           TINYINT UNSIGNED NULL,
    rssi              SMALLINT      NULL,
    last_seen_at      DATETIME(3)   NULL,                 -- reporting phone's clock
    reported_at       DATETIME(3)   NOT NULL,             -- reporting phone's clock
    reported_by       VARCHAR(32)   NOT NULL,             -- node ID of the reporting phone
    simulated         BOOLEAN       NOT NULL,
    updated_at        DATETIME(3)   NOT NULL,             -- cloud clock
    PRIMARY KEY (node_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- Every upload that arrived, duplicates included: the raw data for sync metrics.
CREATE TABLE IF NOT EXISTS sync_receipts (
    id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    sync_key          VARCHAR(120)  NOT NULL,             -- the app's idempotency key
    entity            ENUM('message', 'sosEvent', 'location', 'nodeStatus') NOT NULL,
    entity_id         VARCHAR(64)   NOT NULL,             -- UUID, or node ID for nodeStatus
    op                ENUM('create', 'update') NOT NULL,
    client_id         VARCHAR(128)  NOT NULL,             -- Cognito identity / MQTT client ID
    node_id           VARCHAR(32)   NOT NULL,             -- uploading phone's node ID
    attempt           SMALLINT UNSIGNED NOT NULL,
    queued_at         DATETIME(3)   NOT NULL,             -- phone clock; kept when an update is re-queued
    sent_at           DATETIME(3)   NOT NULL,             -- phone clock
    received_at       DATETIME(3)   NOT NULL,             -- cloud clock
    result            ENUM('stored', 'duplicate', 'updated', 'unchanged') NOT NULL,
    PRIMARY KEY (id),
    KEY idx_receipts_entity (entity, entity_id),
    KEY idx_receipts_received (received_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- Uploads that failed validation, kept for diagnosis.
CREATE TABLE IF NOT EXISTS rejected_uploads (
    id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    client_id         VARCHAR(128)  NOT NULL,
    received_at       DATETIME(3)   NOT NULL,
    reason            VARCHAR(500)  NOT NULL,
    payload           TEXT          NOT NULL,             -- truncated to 4 KB
    PRIMARY KEY (id),
    KEY idx_rejected_received (received_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- Real (not simulated) SOS events that are still open.
CREATE OR REPLACE VIEW active_sos AS
SELECT id, source, status, COALESCE(created_at, first_received_at) AS created_at, first_received_at,
       lat, lon, accuracy_m, note, first_reported_by
FROM sos_events
WHERE status NOT IN ('resolved', 'cancelled') AND simulated = FALSE;

-- Every known position report: saved locations, SOS events and messages with a location.
CREATE OR REPLACE VIEW positions AS
SELECT node_id AS node, lat, lon, recorded_at AS at, 'location' AS kind
FROM locations
UNION ALL
SELECT source AS node, lat, lon, COALESCE(created_at, first_received_at) AS at, 'SOS' AS kind
FROM sos_events WHERE lat IS NOT NULL AND simulated = FALSE
UNION ALL
SELECT sender AS node, lat, lon, COALESCE(created_at, first_received_at) AS at, 'message' AS kind
FROM messages WHERE lat IS NOT NULL;

-- Most recent position per node.
CREATE OR REPLACE VIEW latest_positions AS
SELECT p.node, p.lat, p.lon, p.at, p.kind
FROM positions AS p
WHERE p.at = (SELECT MAX(p2.at) FROM positions AS p2 WHERE p2.node = p.node);

-- Timing of every upload, in seconds. Phone clocks are approximate. sync_delay_s is given for
-- creates only: an update keeps the time its row was first queued, which would overstate it.
CREATE OR REPLACE VIEW sync_metrics AS
SELECT
    id, sync_key, entity, op, node_id, attempt, result, received_at,
    CASE WHEN op = 'create'
         THEN TIMESTAMPDIFF(MICROSECOND, queued_at, received_at) / 1e6 END AS sync_delay_s,
    TIMESTAMPDIFF(MICROSECOND, sent_at, received_at) / 1e6 AS transit_s
FROM sync_receipts;

-- How many different phones carried each SOS to the cloud (opportunistic forwarding).
CREATE OR REPLACE VIEW sos_reach AS
SELECT s.id, s.source, s.simulated, COUNT(DISTINCT r.node_id) AS reporting_phones,
       MIN(r.received_at) AS first_received_at
FROM sos_events AS s
JOIN sync_receipts AS r ON r.entity = 'sosEvent' AND r.entity_id = s.id
GROUP BY s.id, s.source, s.simulated;
