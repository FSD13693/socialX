from html.parser import HTMLParser
from pathlib import Path
import unittest


FRONTEND = Path(__file__).resolve().parents[1]

# Pages that render through the SocialX shell with their own script.
SOCIALX_PAGES = ["inbox", "approvals", "insights", "listening", "admin"]

# Pages that still use dashboard.js, restyled onto the SocialX shell.
LEGACY_PAGES = {
    "monitoring": "monitoring-tab",
    "tickets": "tickets-tab",
    "customers": "customers-tab",
}
ADMIN_LEGACY_PAGES = set()

REDIRECTS = {
    "dashboard": "inbox.html",
    "analytics": "insights.html",
    "team": "admin.html#team",
    "integrations": "admin.html#integrations",
    "settings": "admin.html#settings",
}


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.body = {}
        self.main = None
        self.scripts = set()
        self.refresh = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag == "body":
            self.body = attrs
        if tag == "main":
            self.main = attrs
        if tag == "script" and "src" in attrs:
            self.scripts.add(attrs["src"])
        if tag == "meta" and attrs.get("http-equiv") == "refresh":
            self.refresh = attrs.get("content")


def parse(page: str) -> PageParser:
    parser = PageParser()
    parser.feed((FRONTEND / f"{page}.html").read_text(encoding="utf-8"))
    return parser


class PageContractTests(unittest.TestCase):
    def test_socialx_pages_share_the_navy_shell_and_own_their_script(self):
        for page in SOCIALX_PAGES:
            with self.subTest(page=page):
                parser = parse(page)
                self.assertIsNotNone(parser.main)
                self.assertIn("sidebar", parser.ids)
                self.assertTrue({"app.js", f"{page}.js"} <= parser.scripts)
                self.assertNotIn("dashboard.js", parser.scripts)

    def test_legacy_pages_own_their_section_and_use_the_shell(self):
        all_sections = set(LEGACY_PAGES.values())
        for page, section in LEGACY_PAGES.items():
            with self.subTest(page=page):
                parser = parse(page)
                self.assertEqual(parser.body.get("data-page"), page)
                self.assertIsNotNone(parser.main)
                self.assertIn("sidebar", parser.ids)
                self.assertTrue({"app.js", "legacy.js", "dashboard.js"} <= parser.scripts)
                self.assertEqual(parser.ids & all_sections, {section})
                if page in ADMIN_LEGACY_PAGES:
                    self.assertEqual(parser.body.get("data-admin"), "true")
                    self.assertIn("hidden", parser.main)
                    self.assertIn("adminAccessDenied", parser.ids)
                else:
                    self.assertNotIn("hidden", parser.main)

    def test_retired_pages_redirect_to_their_replacements(self):
        for page, target in REDIRECTS.items():
            with self.subTest(page=page):
                self.assertEqual(parse(page).refresh, f"0; url={target}")

    def test_public_share_page_does_not_require_login_scripts(self):
        parser = parse("share")
        self.assertNotIn("app.js", parser.scripts)
        self.assertIn("insights-view.js", parser.scripts)


if __name__ == "__main__":
    unittest.main()
