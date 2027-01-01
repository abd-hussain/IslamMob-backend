-- Bahrain, Sudan and Mauritania, which 007 left out. The pairs are in drafts/hijri-authority-names.md.
-- A country that already has an authority is left as it is: somebody typed it.
WITH listed(country, id, name_ar, name_en) AS (
    VALUES
        ('BH', 'sharia-sighting-authority', 'هيئة الرؤية الشرعية', 'Sharia Sighting Authority'),
        ('SD', 'islamic-fiqh-academy', 'مجمع الفقه الإسلامي', 'Islamic Fiqh Academy'),
        ('MR', 'national-crescent-committee', 'اللجنة الوطنية للأهلة', 'National Crescent Committee')
)
INSERT INTO hijri_authorities (country, id, name_ar, name_en)
SELECT country, id, name_ar, name_en FROM listed
WHERE NOT EXISTS (
    SELECT 1 FROM hijri_authorities AS saved WHERE saved.country = listed.country
);
