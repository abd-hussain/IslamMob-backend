-- The complete pairs in drafts/hijri-authority-names.md. Keep each country's existing choices intact.
-- Use one statement so both authorities in Iraq and Lebanon see the same starting list.
WITH listed(country, id, name_ar, name_en) AS (
    VALUES
        ('DZ', 'ministry-of-religious-affairs-and-wakfs', 'وزارة الشؤون الدينية والأوقاف', 'Ministry of Religious Affairs and Wakfs'),
        ('EG', 'egypts-dar-al-ifta', 'دار الإفتاء المصرية', 'Egypt''s Dar Al-Ifta'),
        ('IQ', 'sunni-endowment-diwan', 'ديوان الوقف السني', 'Sunni Endowment Diwan'),
        ('IQ', 'office-of-al-sayyid-ali-al-husseini-al-s', 'مكتب السيد علي الحسيني السيستاني', 'Office of Al-Sayyid Ali Al-Husseini Al-Sistani'),
        ('JO', 'general-iftaa-department', 'دائرة الإفتاء العام', 'General Iftaa'' Department'),
        ('KW', 'kuwait-sighting-authority', 'هيئة الرؤية الشرعية', 'Kuwait Sighting Authority'),
        ('LB', 'dar-al-fatwa', 'دار الفتوى في الجمهورية اللبنانية', 'Dar al-Fatwa'),
        ('LB', 'supreme-islamic-shiite-council', 'المجلس الإسلامي الشيعي الأعلى', 'Supreme Islamic Shiite Council'),
        ('MA', 'ministry-of-endowments-and-islamic-affai', 'وزارة الأوقاف والشؤون الإسلامية', 'Ministry of Endowments and Islamic Affairs'),
        ('OM', 'ministry-of-endowments-and-religious-aff', 'وزارة الأوقاف والشؤون الدينية', 'Ministry of Endowments and Religious Affairs'),
        ('PS', 'palestinian-dar-al-iftaa', 'دار الإفتاء الفلسطينية', 'Palestinian Dar al-Iftaa'),
        ('QA', 'crescent-sighting-committee', 'لجنة تحري رؤية الهلال', 'Crescent Sighting Committee'),
        ('SA', 'supreme-court', 'المحكمة العليا', 'Supreme Court'),
        ('SO', 'ministry-of-endowments-and-islamic-affai', 'وزارة الأوقاف والشؤون الإسلامية', 'Ministry of Endowments and Islamic Affairs'),
        ('SY', 'national-committee-on-observing-crescent', 'اللجنة الوطنية لرصد الأهلة', 'National Committee on Observing Crescents'),
        ('TN', 'mufti-of-the-republic', 'مفتي الجمهورية', 'Mufti of the Republic'),
        ('AE', 'uae-council-for-fatwa', 'مجلس الإمارات للإفتاء الشرعي', 'UAE Council for Fatwa')
)
INSERT INTO hijri_authorities (country, id, name_ar, name_en)
SELECT country, id, name_ar, name_en FROM listed
WHERE NOT EXISTS (
    SELECT 1 FROM hijri_authorities AS saved WHERE saved.country = listed.country
);
