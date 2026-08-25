from __future__ import annotations

import unittest

import dashboard.api as api


class PhaseDRegistrationTests(unittest.TestCase):
    def test_pm_providers_are_registered_only_as_additional_inbox_factories(self):
        self.assertEqual(set(api.mission_control.factories or {}), {"linear", "multica", "notion"})
        self.assertEqual(set(api.mission_control.inbox_factories or {}), {"buzz", "linear", "multica", "notion"})


if __name__ == "__main__":
    unittest.main()