from __future__ import annotations

import re
import unittest
from pathlib import Path


class DesktopPhaseBTests(unittest.TestCase):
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

    def test_provider_marks_are_inline_local_svg_assets(self):
        self.assertIn("const PROVIDER_MARKS =", self.source)
        self.assertIn("multica:", self.source)
        self.assertIn("linear:", self.source)
        self.assertIn("notion:", self.source)
        source_mark = self.function_source("SourceMark", "PersonAvatar")
        self.assertIn("jsx('svg'", source_mark)
        self.assertIn("role: 'img'", source_mark)
        self.assertIn("'aria-label'", source_mark)
        self.assertNotIn("Codicon", source_mark)
        self.assertNotIn("http://", source_mark)
        self.assertNotIn("https://", source_mark)

    def test_task_rows_and_detail_use_provider_marks(self):
        task_row = self.function_source("TaskRow", "ProviderErrors")
        detail = self.function_source("TaskDetail", "ConnectorCard")
        self.assertIn("jsx(SourceMark, { source: task.source })", task_row)
        self.assertIn("jsx(SourceMark, { source: task.source })", detail)

    def test_provider_filter_menu_and_connector_groups_use_marks_with_text_labels(self):
        self.assertIn("function ProviderFilterMenu", self.source)
        filters = self.function_source("ProviderFilterMenu", "StatusSelect")
        self.assertIn("jsx(SourceMark, { source, compact: true })", filters)
        self.assertIn("SOURCE_LABELS[source]", filters)
        group = self.function_source("ConnectorGroup", "SetupPanel")
        self.assertIn("jsx(SourceMark, { source })", group)
        self.assertIn("SOURCE_LABELS[source]", group)

    def test_task_rows_and_detail_hide_assignee_and_show_assigned_by(self):
        task_row = self.function_source("TaskRow", "ProviderErrors")
        detail = self.function_source("TaskDetail", "ConnectorCard")
        self.assertIn("jsx(AssignedByInline", task_row)
        self.assertIn("jsx(AssignedBy", detail)
        for surface in (task_row, detail):
            self.assertNotIn("task.assignee", surface)
            self.assertNotIn("label: 'Assignee'", surface)
            self.assertNotIn("Assigned to", surface)
            self.assertNotIn("Created by", surface)

    def test_assigned_by_avatar_has_initials_and_failed_image_fallback(self):
        avatar = self.function_source("PersonAvatar", "AssignedBy")
        assigned_by = self.function_source("AssignedBy", "AssignedByInline")
        assigned_by_inline = self.function_source("AssignedByInline", "FilterMenu")
        self.assertIn("personInitials", avatar)
        self.assertIn("onError", avatar)
        self.assertIn("person?.avatar_url", avatar)
        self.assertIn("'Assigned by'", assigned_by)
        self.assertIn("person?.name || 'Unknown'", assigned_by)
        self.assertIn("jsx(PersonAvatar", assigned_by)
        self.assertIn("Assigned by", assigned_by_inline)
        self.assertIn("jsx(PersonAvatar", assigned_by_inline)


if __name__ == "__main__":
    unittest.main()
