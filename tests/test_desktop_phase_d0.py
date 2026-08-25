from __future__ import annotations

import re
import unittest
from pathlib import Path


class DesktopPhaseD0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).parents[1] / "desktop" / "plugin.js").read_text()

    def function_source(self, name, next_name):
        match = re.search(rf"function {name}\b[\s\S]*?(?=\nfunction {next_name}\b)", self.source)
        assert match is not None
        return match.group(0)

    def test_inbox_filter_is_provider_aware_without_changing_issue_sources(self):
        self.assertIn("const ISSUE_SOURCES = ['all', 'multica', 'linear', 'notion']", self.source)
        self.assertIn("const INBOX_SOURCES = ['all', 'buzz', 'linear', 'multica', 'notion']", self.source)
        pane = self.function_source("InboxPane", "MissionControlPane")
        self.assertIn("item.source === sourceFilter", pane)
        self.assertIn("INBOX_SOURCES.map", pane)
        self.assertIn("const filtered = sourceFiltered", pane)

    def test_inbox_actions_are_driven_by_connection_capabilities(self):
        row = self.function_source("InboxRow", "InboxPane")
        self.assertIn("capabilities.read_scope", row)
        self.assertIn("capabilities.archive_scope", row)
        self.assertIn("capabilities.snooze_scope", row)
        self.assertIn("Mission Control only", row)

    def test_attachable_inbox_context_is_fetched_once_and_linked_to_composer(self):
        pane = self.function_source("InboxPane", "MissionControlPane")
        self.assertIn("/context", pane)
        self.assertIn("linkedContext.set", pane)
        self.assertIn("supports_context", pane)
        row = self.function_source("InboxRow", "InboxPane")
        self.assertIn("capabilities.supports_context", row)

    def test_open_actions_are_removed_and_local_scope_stays_accessible(self):
        row = self.function_source("InboxRow", "InboxPane")
        self.assertNotIn("openInboxSource", row)
        self.assertNotIn("Copy ID", row)
        self.assertIn("'Read in Mission Control only'", row)
        self.assertIn("'Archive in Mission Control only'", row)
        self.assertIn("capabilities.read_scope === 'local' ? jsx(HermesMark", row)
        self.assertNotIn("openTaskSource(selected)", self.source)


if __name__ == "__main__":
    unittest.main()