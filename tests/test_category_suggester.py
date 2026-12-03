import unittest

from category_suggester import suggest_category


class CategorySuggestionTests(unittest.TestCase):
    def test_suggests_categories_from_issue_text(self):
        examples = (
            ("Ceiling fan stopped working", "The lecture hall fan is broken", "Infrastructure"),
            ("Campus wifi", "Internet connection is not working in the computer lab", "IT & Lab"),
            ("Hostel bathroom", "The room water heater is broken", "Hostel"),
            ("Dirty washroom", "Garbage and bad smell in the washroom", "Cleanliness"),
            ("Exam timetable", "Incorrect date on the student examination schedule", "Academic / Admin"),
        )

        for title, description, expected in examples:
            with self.subTest(expected=expected):
                result = suggest_category(title, description)
                self.assertEqual(expected, result["category"])
                self.assertTrue(result["alternatives"])

    def test_empty_text_returns_safe_fallback_without_alternatives(self):
        self.assertEqual(
            {"category": "Other", "alternatives": []},
            suggest_category("", ""),
        )


if __name__ == "__main__":
    unittest.main()
