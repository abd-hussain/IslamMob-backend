-- A migration that has run is never edited: add a new file.
-- Times are UTC texts, see app/clock.py.

CREATE TABLE app_settings (
    platform TEXT PRIMARY KEY CHECK (platform IN ('ios', 'android')),
    latest_version TEXT NOT NULL,
    min_supported_version TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE admin (
    email TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL
);

CREATE TABLE admin_tokens (
    token_hash TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL
);

-- Sign-in tries that did not succeed. No address, no email: only when.
CREATE TABLE login_failures (
    id TEXT PRIMARY KEY,
    tried_at TEXT NOT NULL
);
