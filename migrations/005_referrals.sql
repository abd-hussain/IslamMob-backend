-- A migration that has run is never edited: add a new file.
-- Invitations. No names, numbers or contacts: only hashes of random numbers the app made up.

CREATE TABLE referral_codes (
    code TEXT PRIMARY KEY,
    owner_hash TEXT NOT NULL UNIQUE,
    installs INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

-- Each counted install, so it is counted once. No code here: the data does not say who invited whom.
CREATE TABLE referred_installs (
    install_hash TEXT PRIMARY KEY,
    counted_at TEXT NOT NULL
);
