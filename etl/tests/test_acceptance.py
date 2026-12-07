import unittest

from etl.acceptance import nobel_rows


class AcceptanceMetadataTest(unittest.TestCase):
    def test_award_uses_official_year_when_day_conflicts(self):
        result = nobel_rows({"nobelPrizes": [{
            "awardYear": "2022", "dateAwarded": "2011-10-10", "category": {"en": "Economic Sciences"},
            "categoryFullName": {"en": "Example prize title"}, "laureates": [{"name": "Excluded"}],
        }]})
        self.assertEqual(result, [{"id": "nobel-2022-economic-sciences", "notice_id": "nobel-2022",
                                   "award_no": "economic-sciences", "category": "Economic Sciences",
                                   "title": "Example prize title", "publication_date": "2022"}])
