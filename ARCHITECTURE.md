# Architecture

Mission Control is a hybrid Hermes plugin: a native Desktop surface backed by a namespaced Python API.

## Package boundary

- `desktop/plugin.js` — uncompiled ESM UI using the Hermes Plugin SDK and the app-provided React runtime.
- `dashboard/manifest.json` — declares the hidden backend plugin surface.
- `dashboard/api/` — FastAPI routes mounted below `/api/plugins/mission-control`.
- `dashboard/api/connectors/` — provider adapters for task and inbox contracts.

The Desktop pane uses the primary Hermes backend deliberately. Mission Control is a global cockpit; switching the active chat profile must not silently switch the task and notification source.

## Data contracts

Task providers return `NormalizedTask` plus `TaskContext`. Inbox providers return `NormalizedInboxItem`. Both carry the provider source and a stable local `connection_id`, so native IDs remain attributable when multiple accounts use the same provider.

Normalized status categories are display-only: `backlog`, `unstarted`, `started`, `completed`, `canceled`, and `unknown`. Status mutations always send the provider-native status ID through the exact originating connection.

Provider URLs are validated data, not an assumed Desktop capability. Mission Control does not derive client URLs from backend infrastructure and currently exposes no universal Open action.

## Fan-out and failure isolation

The service builds a connector instance per connection and polls active connections concurrently with bounded concurrency. A failed connection contributes a scoped error but does not suppress healthy results, including another account on the same provider.

Issue results are capped at 100 per connection. Inbox connectors return unread items only; the merged queue is capped at 200 items.

## Read semantics

Read behavior is intentionally not universal:

- **Linear and Multica:** provider-native read and archive.
- **Buzz:** provider-native read; local archive and snooze.
- **Notion:** local read and archive for snapshot-derived activity.
- **Issues:** device-local acknowledgement of the current `updated_at` version. Acknowledging an issue never closes or hides the provider task.

The Desktop stores issue acknowledgement in plugin-scoped storage. Backend local inbox state is profile-scoped under `$HERMES_HOME/mission-control/inbox-state/`.

## Provider adapters

- **Multica** supports plugin-managed API credentials and an external CLI fallback. External credentials are read in place and never copied.
- **Linear** uses GraphQL with bounded pagination and provider-native notification mutations.
- **Notion** inspects one selected data-source schema, stores stable property IDs, and uses bounded snapshot comparison for activity.
- **Buzz** executes an externally installed CLI with an inherited or explicitly configured runtime environment. Channel and event selection is stored by Mission Control; authentication remains external.

## Secrets and persistence

Plugin-managed Multica, Linear, and Notion credentials live in `$HERMES_HOME/mission-control/config.json`. Schema v2 stores isolated connection records and atomically migrates legacy single-account entries to deterministic default IDs.

Writes use a temporary file plus `os.replace`. On POSIX systems, the configuration directory is mode `0700` and files are mode `0600`. This is filesystem protection, not encryption at rest.

Connection summaries are explicitly reduced to non-secret identity, workspace, and data-source fields. Configuration routes validate new access before replacing an existing credential and never echo submitted tokens.

## Trust boundary

The backend routes inherit Hermes' transport, profile, and host trust boundary. Mission Control adds input validation and provider isolation, but it is not an authorization gateway. Only enable it on a Hermes backend trusted to hold the connected provider credentials.
