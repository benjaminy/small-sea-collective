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
    protocol TEXT NOT NULL,
    url TEXT NOT NULL,
    bucket TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    -- Set when the session reads a NoteToSelf the Hub must decrypt: the
    -- pending participant whose device-local key decrypts it, and the
    -- publication context IDs from the welcome bundle.
    participant_hex TEXT,
    note_to_self_team_id BLOB,
    note_to_self_berth_id BLOB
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
