from __future__ import annotations

import re
import unittest
from pathlib import Path


class DesktopPhaseC2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).parents[1] / "desktop" / "plugin.js").read_text()

    def function_source(self, name, next_name):
        match = re.search(rf"function {name}\b[\s\S]*?(?=\nfunction {next_name}\b)", self.source)
        assert match is not None
        return match.group(0)

    def test_connector_setup_requires_explicit_buzz_channels_and_event_types(self):
        card = self.function_source("ConnectorCard", "ConnectorGroup")
        self.assertIn("'/connectors/buzz/discover'", card)
        self.assertIn("channel_ids: selectedBuzzChannels", card)
        self.assertIn("event_types: selectedBuzzEvents", card)
        self.assertIn("'Mentions'", card)
        self.assertIn("'Direct replies'", card)
        self.assertIn("selectedBuzzChannels.length > 0", card)
        self.assertIn("selectedBuzzEvents.length > 0", card)

    def test_setup_adds_only_buzz_beyond_issue_sources(self):
        self.assertIn("const ISSUE_SOURCES = ['all', 'multica', 'linear', 'notion']", self.source)
        self.assertIn("const SETUP_SOURCES = ['multica', 'linear', 'notion', 'buzz']", self.source)
        setup = self.function_source("SetupPanel", "PrimaryTabs")
        self.assertIn("SETUP_SOURCES.map", setup)
        self.assertNotIn("slack", setup.lower())
        self.assertNotIn("discord", setup.lower())

    def test_mission_control_api_is_pinned_to_primary_backend_across_profile_switches(self):
        self.assertIn("function primaryMissionRest", self.source)
        self.assertIn("path: `/api/plugins/${ID}${suffix}`", self.source)
        self.assertIn("profile: null", self.source)
        self.assertIn("ctx = { ...pluginCtx, rest: primaryMissionRest }", self.source)

    def test_inbox_row_adds_native_buzz_read_and_keeps_cleanup_actions_local(self):
        row = self.function_source("InboxRow", "InboxPane")
        self.assertIn("onRead", row)
        self.assertIn("jsx(SourceMark, { source: item.source, compact: true })", row)
        self.assertIn("'Read'", row)
        self.assertIn("jsx(HermesMark", row)
        self.assertIn("'Archive'", row)
        self.assertNotIn("'Archive locally'", row)
        self.assertIn("'Snooze 1h'", row)
        self.assertNotIn("openInboxSource(item)", row)
        self.assertNotIn("'Open'", row)
        self.assertNotIn("'Copy ID'", row)
        self.assertNotIn("'Copy link'", row)

        inbox = self.function_source("InboxPane", "MissionControlPane")
        self.assertIn("/read", inbox)
        self.assertIn("queryClient.setQueryData(INBOX_KEY", inbox)
        self.assertIn("/archive", inbox)
        self.assertIn("/snooze", inbox)
        self.assertIn("queryClient.invalidateQueries({ queryKey: INBOX_KEY })", inbox)


if __name__ == "__main__":
    unittest.main()
