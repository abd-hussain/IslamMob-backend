-- The history of the changes saved through the admin panel. No user and no address: only what changed, and when.

CREATE TABLE history (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    happened_at TEXT NOT NULL,
    entry TEXT NOT NULL
);

-- One row. `started_at` is written by app/db.py right after this file has run.
CREATE TABLE history_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    started_at TEXT NOT NULL,
    last_id INTEGER NOT NULL
);

INSERT INTO history_state (id, started_at, last_id) VALUES (1, '', 0);
