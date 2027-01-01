# Hijri authority names

The Islamic Reviewer's table of 30 December 2026, as recorded in
`IslamMob-admin/lib/hijri.dart` (`listedAuthorities`). IDs come from
`IslamMob-admin/test/hijri_test.dart`. Keep the spelling and IDs exactly as shown.

Migrations `007` and `008` add the 20 rows across 18 countries, with no month dates.
Only Iraq and Lebanon offer a choice.

**Bahrain, Mauritania and Sudan, added 1 January 2027.** On 30 December 2026 the
founder chose the Reviewer's plain translations. Their IDs were given to the
backend on 1 January, and the English here is what those IDs spell by the panel's
ID rule. **To be checked against the Reviewer's table**, which the backend has not
seen.

| Country | ID | Arabic | English |
|---|---|---|---|
| DZ | ministry-of-religious-affairs-and-wakfs | وزارة الشؤون الدينية والأوقاف | Ministry of Religious Affairs and Wakfs |
| BH | sharia-sighting-authority | هيئة الرؤية الشرعية | Sharia Sighting Authority |
| EG | egypts-dar-al-ifta | دار الإفتاء المصرية | Egypt's Dar Al-Ifta |
| IQ | sunni-endowment-diwan | ديوان الوقف السني | Sunni Endowment Diwan |
| IQ | office-of-al-sayyid-ali-al-husseini-al-s | مكتب السيد علي الحسيني السيستاني | Office of Al-Sayyid Ali Al-Husseini Al-Sistani |
| JO | general-iftaa-department | دائرة الإفتاء العام | General Iftaa' Department |
| KW | kuwait-sighting-authority | هيئة الرؤية الشرعية | Kuwait Sighting Authority |
| LB | dar-al-fatwa | دار الفتوى في الجمهورية اللبنانية | Dar al-Fatwa |
| LB | supreme-islamic-shiite-council | المجلس الإسلامي الشيعي الأعلى | Supreme Islamic Shiite Council |
| MR | national-crescent-committee | اللجنة الوطنية للأهلة | National Crescent Committee |
| MA | ministry-of-endowments-and-islamic-affai | وزارة الأوقاف والشؤون الإسلامية | Ministry of Endowments and Islamic Affairs |
| OM | ministry-of-endowments-and-religious-aff | وزارة الأوقاف والشؤون الدينية | Ministry of Endowments and Religious Affairs |
| PS | palestinian-dar-al-iftaa | دار الإفتاء الفلسطينية | Palestinian Dar al-Iftaa |
| QA | crescent-sighting-committee | لجنة تحري رؤية الهلال | Crescent Sighting Committee |
| SA | supreme-court | المحكمة العليا | Supreme Court |
| SO | ministry-of-endowments-and-islamic-affai | وزارة الأوقاف والشؤون الإسلامية | Ministry of Endowments and Islamic Affairs |
| SD | islamic-fiqh-academy | مجمع الفقه الإسلامي | Islamic Fiqh Academy |
| SY | national-committee-on-observing-crescent | اللجنة الوطنية لرصد الأهلة | National Committee on Observing Crescents |
| TN | mufti-of-the-republic | مفتي الجمهورية | Mufti of the Republic |
| AE | uae-council-for-fatwa | مجلس الإمارات للإفتاء الشرعي | UAE Council for Fatwa |

Leave out Yemen, Libya, Djibouti, Comoros and the Kurdistan Region.
Umm al-Qura is the calculated fallback when no announced date applies.
