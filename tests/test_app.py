from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from scraper import Expert, ScrapeError, extract_experts, validate_public_url
from storage import initialize_database, list_experts, save_experts

FIXTURES = Path(__file__).resolve().parents[2] / "test-sources" / "fixtures"


SPEAKER_PAGE = """
<div class="sf-event-speaker-container">
  <div class="sf-event-single-speaker">
    <h3>Dr. Ada Orbit</h3><p>Mission Director</p><p>Orbital Research</p>
    <a href="#" data-bio="A nested biography"><span>Read Bio</span></a>
  </div>
  <div class="sf-event-single-speaker">
    <h3>Sam Example</h3><p>Flight Engineer</p><p>Space Lab</p>
  </div>
</div>
"""


class ExpertExtractionTests(unittest.TestCase):
    def test_extracts_six_speakers_from_supplied_fixture_a(self):
        html = (FIXTURES / "experts-a.html").read_text()
        experts = extract_experts(html, "https://example.org/experts-a")
        self.assertEqual(6, len(experts))
        self.assertEqual("Alice Morgan", experts[0].name)
        self.assertEqual("Research Lead", experts[0].role)
        self.assertEqual("Northstar Labs", experts[0].organization)
        self.assertNotIn("This is not an expert", [expert.name for expert in experts])

    def test_extracts_two_speakers_from_supplied_fixture_b(self):
        html = (FIXTURES / "experts-b.html").read_text()
        experts = extract_experts(html, "https://example.org/experts-b")
        self.assertEqual(["Grace Chen", "Hugo Silva"], [expert.name for expert in experts])

    def test_empty_speaker_section_returns_no_results(self):
        html = (FIXTURES / "empty.html").read_text()
        self.assertEqual([], extract_experts(html, "https://example.org/empty"))

    def test_rejects_local_or_non_web_addresses(self):
        for url in ("http://localhost/admin", "http://127.0.0.1/", "file:///etc/passwd"):
            with self.subTest(url=url), self.assertRaises(ScrapeError):
                validate_public_url(url)

    def test_extracts_space_foundation_speaker_cards(self):
        experts = extract_experts(SPEAKER_PAGE, "https://example.org/event")
        self.assertEqual(
            [
                ("Dr. Ada Orbit", "Mission Director", "Orbital Research"),
                ("Sam Example", "Flight Engineer", "Space Lab"),
            ],
            [(expert.name, expert.role, expert.organization) for expert in experts],
        )
        self.assertTrue(all(expert.source_url == "https://example.org/event" for expert in experts))

    def test_deduplicates_experts_by_name_and_organization(self):
        repeated = SPEAKER_PAGE.replace(
            "</div>\n</div>",
            """</div>
  <div class="sf-event-single-speaker"><h3>Dr. Ada Orbit</h3>
    <p>Another title</p><p>Orbital Research</p></div>
</div>""",
        )
        experts = extract_experts(repeated, "https://example.org/event")
        self.assertEqual(2, len(experts))

    def test_page_without_speaker_cards_returns_no_results(self):
        self.assertEqual([], extract_experts("<h1>Event</h1>", "https://example.org"))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "experts.sqlite3"
        initialize_database(self.database)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_retain_appends_without_duplicate_identity(self):
        first = Expert("Ada Orbit", "Director", "Orbital Research", "https://one.test")
        duplicate = Expert("ada orbit", "Updated role", "orbital research", "https://two.test")
        second = Expert("Sam Example", "Engineer", "Space Lab", "https://two.test")
        save_experts(self.database, [first], "retain")
        save_experts(self.database, [duplicate, second], "retain")
        saved = list_experts(self.database)
        self.assertEqual(2, len(saved))
        ada = next(expert for expert in saved if expert["name"] == "Ada Orbit")
        self.assertEqual("https://one.test", ada["source_url"])

    def test_replace_changes_collection_only_after_records_are_available(self):
        first = Expert("Ada Orbit", "Director", "Orbital Research", "https://one.test")
        second = Expert("Sam Example", "Engineer", "Space Lab", "https://two.test")
        save_experts(self.database, [first], "retain")
        save_experts(self.database, [second], "replace")
        self.assertEqual(["Sam Example"], [item["name"] for item in list_experts(self.database)])
        self.assertEqual(0, save_experts(self.database, [], "replace"))
        self.assertEqual(["Sam Example"], [item["name"] for item in list_experts(self.database)])

    def test_duplicate_in_replace_rolls_back_the_previous_collection(self):
        first = Expert("Ada Orbit", "Director", "Orbital Research", "https://one.test")
        save_experts(self.database, [first], "retain")
        duplicate = Expert("Sam Example", "Engineer", "Space Lab", "https://two.test")
        duplicate_again = Expert("sam example", "Pilot", "space lab", "https://two.test")
        with self.assertRaises(sqlite3.IntegrityError):
            save_experts(self.database, [duplicate, duplicate_again], "replace")
        self.assertEqual(["Ada Orbit"], [item["name"] for item in list_experts(self.database)])


class FlaskRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(Path(self.temp_dir.name) / "experts.sqlite3"),
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def post_form(self, **overrides):
        form = {
            "url": "https://example.org/event",
            "limit": "5",
            "mode": "retain",
        }
        form.update(overrides)
        return self.client.post("/search", data=form)

    def test_homepage_shows_polished_form_and_empty_state(self):
        response = self.client.get("/")
        self.assertEqual(200, response.status_code)
        self.assertIn(b"Collect from a public page", response.data)
        self.assertIn(b"Your next great connection starts here", response.data)

    def test_invalid_fields_return_guidance_without_fetching(self):
        with patch("app.scrape_experts") as scrape:
            response = self.post_form(url="file:///etc/passwd", limit="0")
        self.assertEqual(400, response.status_code)
        self.assertIn(b"valid public URL", response.data)
        self.assertIn(b"between 1 and 100", response.data)
        scrape.assert_not_called()

    def test_successful_retain_scrape_renders_expert_results(self):
        expert = Expert("Ada Orbit", "Mission Director", "Orbital Research", "https://example.org/event")
        with patch("app.scrape_experts", return_value=[expert]):
            response = self.post_form()
        self.assertEqual(200, response.status_code)
        self.assertIn(b"Ada Orbit", response.data)
        self.assertIn(b"1 expert collected into your collection", response.data)

    def test_scrape_limit_is_applied_before_records_are_saved(self):
        experts = [
            Expert(f"Expert {number}", "Researcher", "Space Lab", "https://example.org/event")
            for number in range(7)
        ]
        with patch("app.scrape_experts", return_value=experts):
            response = self.post_form(limit="3")
        self.assertEqual(3, len(list_experts(self.app.config["DATABASE"])))
        self.assertIn(b"3 experts collected into your collection", response.data)

    def test_failed_replacement_preserves_saved_data(self):
        original = Expert("Ada Orbit", "Mission Director", "Orbital Research", "https://old.test")
        save_experts(self.app.config["DATABASE"], [original], "retain")
        with patch("app.scrape_experts", side_effect=ScrapeError("network failure")):
            response = self.post_form(mode="replace")
        self.assertIn(b"network failure", response.data)
        self.assertEqual(["Ada Orbit"], [item["name"] for item in list_experts(self.app.config["DATABASE"])])

    def test_empty_page_does_not_clear_saved_records(self):
        original = Expert("Ada Orbit", "Mission Director", "Orbital Research", "https://old.test")
        save_experts(self.app.config["DATABASE"], [original], "retain")
        with patch("app.scrape_experts", return_value=[]):
            response = self.post_form(mode="replace")
        self.assertIn(b"saved collection has not changed", response.data)
        self.assertEqual(["Ada Orbit"], [item["name"] for item in list_experts(self.app.config["DATABASE"])])

    def test_saved_experts_are_available_after_app_restart(self):
        expert = Expert("Ada Orbit", "Mission Director", "Orbital Research", "https://example.org/event")
        save_experts(self.app.config["DATABASE"], [expert], "retain")
        restarted_app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.app.config["DATABASE"],
            }
        )
        response = restarted_app.test_client().get("/")
        self.assertIn(b"Ada Orbit", response.data)


if __name__ == "__main__":
    unittest.main()
