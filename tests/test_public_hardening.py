from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.verify_package import check_public_tree


class PublicHardeningTests(unittest.TestCase):
    def rejected(self, relative: str, content: str = "safe fixture") -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(AssertionError):
                check_public_tree(root)

    def test_rejects_forbidden_names_case_insensitively(self):
        for name in ("ClAuDe.Md", "agents.MD", "Next_Phase.md", ".ENV.local"):
            with self.subTest(name=name):
                self.rejected(name)

    def test_rejects_runtime_and_private_data_directories(self):
        for directory in ("logs", "Sessions", "runtime-state", "uploads", "review-packages"):
            with self.subTest(directory=directory):
                self.rejected(f"{directory}/fixture.json")

    def test_rejects_personal_paths_private_hosts_and_secret_signatures(self):
        fixtures = (
            "/Users/" + "mero/workspace",
            "https://service" + ".internal/api",
            "https://192" + ".168.1.10/api",
            "ghp" + "_fixturevalue",
            "-----BEGIN " + "PRIVATE KEY-----",
        )
        for content in fixtures:
            with self.subTest(content=content[:20]):
                self.rejected("fixture.md", content)

    def test_current_public_tree_passes(self):
        check_public_tree(Path(__file__).resolve().parents[1])

    def test_desktop_locale_follows_the_user_environment(self):
        source = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text(encoding="utf-8")
        self.assertGreaterEqual(source.count("navigator.language || 'en'"), 3)
        self.assertNotIn("RelativeTimeFormat('de'", source)
        self.assertNotIn("'en-US'", source)

    def test_scanner_covers_new_text_extensions_and_any_checkout_name(self):
        with tempfile.TemporaryDirectory(prefix="mission-control-checkout-") as tmp:
            root = Path(tmp)
            (root / "settings.toml").write_text("https://service" + ".internal/api", encoding="utf-8")
            with self.assertRaises(AssertionError):
                check_public_tree(root)


if __name__ == "__main__":
    unittest.main()
