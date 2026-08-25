from __future__ import annotations

import re
import unittest
from pathlib import Path


class DesktopPhaseC1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).resolve().parents[1] / "desktop" / "plugin.js").read_text()

    def function_source(self, name: str, next_name: str) -> str:
        match = re.search(
            rf"function {name}\b.*?(?=\nfunction {next_name}\b)",
            self.source,
            re.DOTALL,
        )
        self.assertIsNotNone(match, f"missing function {name}")
        assert match is not None
        return match.group(0)

    def test_primary_navigation_has_issues_and_inbox_tabs(self):
        tabs = self.function_source("PrimaryTabs", "InboxRow")
        self.assertIn("'Issues'", tabs)
        self.assertIn("'Inbox'", tabs)
        self.assertIn("role: 'tablist'", tabs)
        self.assertIn("role: 'tab'", tabs)
        self.assertIn("'aria-selected'", tabs)
        self.assertNotIn("'My Work'", self.source)

    def test_inbox_has_its_own_query_and_does_not_reuse_tasks(self):
        self.assertIn("const INBOX_KEY = [ID, 'inbox']", self.source)
        inbox = self.function_source("InboxPane", "MissionControlPane")
        pane = self.source[self.source.index("function MissionControlPane"):self.source.index("\nexport default")]
        self.assertIn("ctx.rest('/inbox')", pane)
        self.assertIn("inboxQuery", inbox)
        self.assertNotIn("TASKS_KEY", inbox)
        self.assertNotIn("/tasks", inbox)

    def test_inbox_shell_covers_loading_empty_partial_error_and_filter_states(self):
        inbox = self.function_source("InboxPane", "MissionControlPane")
        self.assertIn("'Loading inbox…'", inbox)
        self.assertIn("jsx(ProviderErrors, { errors })", inbox)
        self.assertIn("'Inbox is empty'", inbox)
        self.assertIn("'All caught up.'", inbox)
        self.assertIn("jsx(FilterMenu", inbox)
        self.assertIn("label: 'Filter inbox provider'", inbox)
        self.assertIn("inboxQuery.error && !inboxQuery.data", inbox)

    def test_secondary_filters_are_compact_menus_not_persistent_rows(self):
        menu = self.function_source("FilterMenu", "ProviderFilterMenu")
        issues = self.source[self.source.index("function MissionControlPane"):self.source.index("\nexport default")]
        inbox = self.function_source("InboxPane", "MissionControlPane")
        self.assertIn("'aria-expanded': open", menu)
        self.assertIn("className: 'absolute right-0", menu)
        self.assertIn("style: { top: '4.5rem' }", menu)
        self.assertIn("value !== defaultValue", menu)
        self.assertIn("jsx(ProviderFilterMenu", issues)
        self.assertIn("jsx(FilterMenu", inbox)
        self.assertNotIn("function ProviderFilters", self.source)
        self.assertNotIn("function InboxFilters", self.source)


if __name__ == "__main__":
    unittest.main()