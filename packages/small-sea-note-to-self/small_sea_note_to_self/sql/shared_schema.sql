PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS user_device (
    id BLOB PRIMARY KEY,
    bootstrap_encryption_key BLOB NOT NULL,
    signing_key BLOB NOT NULL,
    label TEXT
);

CREATE TABLE IF NOT EXISTS nickname (
    id BLOB PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team (
    id BLOB PRIMARY KEY,
    name TEXT NOT NULL,
    self_in_team BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS app (
    id BLOB PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_app_berth (
    id BLOB PRIMARY KEY,
    app_id BLOB NOT NULL,
    team_id BLOB NOT NULL,
    FOREIGN KEY (app_id) REFERENCES app(id) ON DELETE CASCADE,
    FOREIGN KEY (team_id) REFERENCES team(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cloud_storage (
    id BLOB PRIMARY KEY,
    protocol TEXT NOT NULL,
    url TEXT NOT NULL,
    client_id TEXT,
    path_metadata TEXT
);

CREATE TABLE IF NOT EXISTS berth_cloud_allocation (
    id BLOB PRIMARY KEY,
    berth_id BLOB NOT NULL,
    cloud_storage_id BLOB NOT NULL,
    location TEXT NOT NULL,
    created_at TEXT NOT NULL,
    -- HTTPS base URL teammates read from, when storage setup turned on public
    -- reads somewhere other than the protocol's own reader, and NULL otherwise.
    -- Written by the Hub as a setup result.
    read_url TEXT,
    -- Google Drive only: the file ID setup gives the berth's index, generated
    -- by Drive before the allocation was written, so every device's setup
    -- creates the same index. `location` holds the folder's generated ID.
    -- Written by the Manager when it allocates; NULL for other protocols.
    index_file_id TEXT,
    FOREIGN KEY (cloud_storage_id) REFERENCES cloud_storage(id)
);

-- Deliberately not unique on berth_id. Two of a participant's devices can each
-- rotate the same berth while disconnected, and refusing the merged rows here
-- would reject the whole source instead of making the disagreement visible.
-- The invariant is now a stated rule the Manager projects and the Hub enforces:
-- one live allocation per berth after resolution, and more than one live
-- candidate means a held pause.
CREATE INDEX IF NOT EXISTS idx_berth_cloud_allocation_berth
    ON berth_cloud_allocation(berth_id);

CREATE TABLE IF NOT EXISTS notification_service (
    id BLOB PRIMARY KEY,
    protocol TEXT NOT NULL,
    url TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_device_key (
    team_id BLOB NOT NULL,
    device_id BLOB NOT NULL,
    public_key BLOB NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    PRIMARY KEY (team_id, device_id),
    FOREIGN KEY (team_id) REFERENCES team(id),
    FOREIGN KEY (device_id) REFERENCES user_device(id)
);
