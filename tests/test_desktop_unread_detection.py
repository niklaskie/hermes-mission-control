from __future__ import annotations

import re
import unittest
from pathlib import Path


class DesktopUnreadDetectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text()

    def function_source(self, name: str, next_name: str) -> str:
        match = re.search(rf"function {name}\b.*?(?=\nfunction {next_name}\b)", self.source, re.DOTALL)
        self.assertIsNotNone(match, f"missing function {name}")
        assert match is not None
        return match.group(0)

    def test_tabs_show_unread_counts_for_issues_and_inbox(self):
        tabs = self.function_source("PrimaryTabs", "InboxRow")
        self.assertIn("issueUnreadCount", tabs)
        self.assertIn("inboxUnreadCount", tabs)
        self.assertIn("tab.unreadCount", tabs)
        self.assertIn("aria-label", tabs)

    def test_issue_updates_are_seeded_then_stay_unread_until_explicit_read(self):
        pane = self.function_source("MissionControlPane", "export default") if False else self.source[self.source.index("function MissionControlPane"):self.source.index("\nexport default")]
        self.assertIn("ISSUE_READ_VERSIONS_KEY", self.source)
        self.assertIn("seedIssueReadVersions", pane)
        self.assertIn("acknowledgeIssue", pane)
        self.assertIn("task.updated_at", pane)
        row = self.function_source("TaskRow", "ProviderErrors")
        self.assertIn("unread", row)
        self.assertIn("onRead", row)
        self.assertIn("Read in Mission Control", row)

    def test_inbox_read_optimistically_removes_item_and_both_queries_poll_in_parent(self):
        pane = self.source[self.source.index("function MissionControlPane"):self.source.index("\nexport default")]
        inbox = self.function_source("InboxPane", "MissionControlPane")
        self.assertIn("items: (current.items || []).filter", inbox)
        self.assertNotIn("useQuery({ queryKey: INBOX_KEY", inbox)
        self.assertIn("useQuery({ queryKey: TASKS_KEY", pane)
        self.assertIn("useQuery({ queryKey: INBOX_KEY", pane)
        self.assertNotIn("enabled: activeTab === 'issues'", pane)


if __name__ == "__main__":
    unittest.main()
