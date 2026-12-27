PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS session (
    id BLOB PRIMARY KEY,
    token BLOB NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    duration_sec INTEGER,
    participant_id BLOB NOT NULL,
    team_id BLOB NOT NULL,
    team_name TEXT NOT NULL,
    app_id BLOB NOT NULL,
    app_name TEXT NOT NULL,
    berth_id BLOB NOT NULL,
    mode TEXT NOT NULL,
    client TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_session (
    id BLOB PRIMARY KEY,
    participant_hex TEXT NOT NULL,
    team_name TEXT NOT NULL,
    app_name TEXT NOT NULL,
    client_name TEXT NOT NULL,
    mode TEXT NOT NULL,
    pin TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bootstrap_session (
    id BLOB PRIMARY KEY,
    token BLOB NOT NULL,
    -- A plain session reads this location and returns the stored bytes.
    protocol TEXT,
    url TEXT,
    bucket TEXT,
    -- A decrypting session names the participant and the hash of the join
    -- attempt's secret. On every read, the Hub takes the location and
    -- publication context from that participant's pending identity join,
    -- refuses unless it is still this attempt, and decrypts with its staged key.
    participant_hex TEXT,
    attempt_secret_hash BLOB,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    CHECK ((participant_hex IS NULL) = (attempt_secret_hash IS NULL)),
    CHECK ((participant_hex IS NULL) = (protocol IS NOT NULL AND url IS NOT NULL AND bucket IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS unknown_app_sighting (
    participant_hex TEXT NOT NULL,
    app_name TEXT NOT NULL,
    team_name TEXT NOT NULL,
    client_name TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    seen_count INTEGER NOT NULL,
    reason TEXT NOT NULL,
    UNIQUE(participant_hex, app_name, team_name, client_name)
);

CREATE TABLE IF NOT EXISTS granted_app (
    participant_id BLOB NOT NULL,
    team_name TEXT NOT NULL,
    app_name TEXT NOT NULL,
    first_granted_at TEXT NOT NULL,
    PRIMARY KEY(participant_id, team_name, app_name)
);

CREATE TABLE IF NOT EXISTS known_commit (
    participant_id BLOB NOT NULL,
    berth_id BLOB NOT NULL,
    commit_id TEXT NOT NULL,
    PRIMARY KEY(participant_id, berth_id, commit_id)
);
