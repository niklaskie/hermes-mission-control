"""Mission Control native plugin registration.

The MVP contributes no agent tools or lifecycle hooks. Its Python surface is
mounted through dashboard/manifest.json and its Desktop surface through
 desktop/plugin.js.
"""


def register(ctx):
    """Register no core-facing capabilities for the MVP."""

    return None
