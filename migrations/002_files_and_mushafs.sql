-- A migration that has run is never edited: add a new file.

-- What was uploaded. The content is in the folder ISLAMMOB_FILES_DIR, under the same name.
CREATE TABLE files (
    name TEXT PRIMARY KEY,
    content_type TEXT NOT NULL,
    size_bytes BIGINT NOT NULL,
    created_at TEXT NOT NULL
);

-- The Quran copies. The state (draft, checked, published, hidden, withdrawn) is worked out, see app/mushafs.py.
CREATE TABLE mushafs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    language TEXT NOT NULL,
    preview_file TEXT REFERENCES files (name),
    pdf_file TEXT NOT NULL REFERENCES files (name),
    sorah_to_page_numbers TEXT NOT NULL,
    juz_to_page_numbers TEXT NOT NULL,
    hidden BOOLEAN NOT NULL,
    position INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    review_result TEXT CHECK (review_result IN ('passed', 'failed')),
    review_date TEXT,
    review_note TEXT,
    published_at TEXT,
    withdrawn_at TEXT,
    replaced_by TEXT REFERENCES mushafs (id),
    replacement_coming BOOLEAN,
    updated_at TEXT NOT NULL
);
