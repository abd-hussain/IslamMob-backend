-- The announced start of Hijri months, as the founder enters it. Nothing in these tables is calculated.

CREATE TABLE hijri_authorities (
    country TEXT NOT NULL,
    id TEXT NOT NULL,
    name_ar TEXT NOT NULL,
    name_en TEXT NOT NULL,
    PRIMARY KEY (country, id)
);

CREATE TABLE hijri_months (
    country TEXT NOT NULL,
    authority TEXT NOT NULL,
    month TEXT NOT NULL,
    starts_on TEXT NOT NULL,
    PRIMARY KEY (country, authority, month),
    FOREIGN KEY (country, authority) REFERENCES hijri_authorities (country, id)
);
