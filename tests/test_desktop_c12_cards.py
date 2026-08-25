from __future__ import annotations

import re
import unittest
from pathlib import Path


class DesktopC12CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text()

    def function_source(self, name: str, next_name: str) -> str:
        match = re.search(rf"function {name}\b.*?(?=\nfunction {next_name}\b)", self.source, re.DOTALL)
        self.assertIsNotNone(match, f"missing function {name}")
        assert match is not None
        return match.group(0)

    def test_mission_control_uses_a_dedicated_window_layout_icon(self):
        icon = self.function_source("MissionControlIcon", "SourceMark")
        self.assertIn("jsx('svg'", icon)
        self.assertIn("'aria-label': 'Mission Control'", icon)
        self.assertGreaterEqual(icon.count("jsx('rect'"), 3)
        self.assertGreaterEqual(self.source.count("jsx(MissionControlIcon"), 2)
        self.assertNotIn("name: 'compass'", self.source)

    def test_cards_show_human_issue_id_project_and_locale_aware_created_date_in_header(self):
        row = self.function_source("TaskRow", "ProviderErrors")
        self.assertIn("task.key || displayIssueId(task.id)", row)
        self.assertIn("task.container?.name", row)
        self.assertIn("createdLabel(task.created_at)", row)
        self.assertNotIn("relativeTimestamp(task.updated_at)", row)
        self.assertIn("return `Created ${", self.source)
        self.assertIn("navigator.language || 'en'", self.source)
        self.assertNotIn("'en-US'", self.source)

    def test_assigned_by_is_compact_inside_the_status_metadata_strip(self):
        row = self.function_source("TaskRow", "ProviderErrors")
        status_index = row.index("jsx(StatusSelect")
        assigned_index = row.index("jsx(AssignedByInline")
        self.assertGreater(assigned_index, status_index)
        self.assertNotIn("jsx(AssignedBy, { person: task.creator, compact: true })", row)
        self.assertNotIn("ml-auto max-w-36", row)


if __name__ == "__main__":
    unittest.main()