# Hermes Mission Control

A native **Issues + Inbox cockpit for Hermes Desktop**.

Mission Control keeps assigned work and actionable notifications next to the agent conversation without trying to replace the systems that own them. It normalizes Multica, Linear, Notion, and Buzz into a compact pane, preserves provider-native IDs and actions, and can attach one issue or inbox item as one-time context to the next Hermes prompt.

> Mission Control is an independent community plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent). It is not part of Hermes Core.

## Why it exists

Work is usually split across a task system, one or more notification feeds, and the agent that helps execute it. Mission Control closes that gap:

- **Issues** shows open work assigned to the connected identity.
- **Inbox** shows unread provider events that still need attention.
- **Attach to chat** transfers bounded source context into the next prompt once.
- **Native actions stay native**: status, read, and archive operations are routed back to the owning provider where supported.
- **Partial failure is isolated**: one broken account does not hide healthy providers.

## Features

- Native Hermes Desktop pane with Issues and Inbox tabs.
- Provider and unread filters, unread counters, manual refresh, and 30-second polling.
- Normalized task identity, status category, priority, due date, creator, project, and source attribution.
- Provider-native status updates for Multica, Linear, and Notion.
- Multi-account connections for API-backed issue providers.
- Per-connection health, enable/disable, access replacement, and removal.
- Provider-specific inbox semantics instead of a misleading universal action model.
- Device-local issue acknowledgement that never changes provider task state.
- Profile-scoped configuration with atomic writes and restrictive POSIX permissions.
- No Hermes Core patch and no additional runtime dependency beyond a current Hermes installation.

## Provider matrix

| Provider | Issues | Inbox | Write behavior | Important boundary |
| --- | --- | --- | --- | --- |
| **Multica** | Assigned, open issues | Native notifications | Native status, read, and archive | Can reuse an external Multica CLI connection without copying its credentials |
| **Linear** | Assigned, open issues | Native notifications | Native status, read, and archive | Uses a personal API key; no OAuth flow |
| **Notion** | One mapped task data source per connection | Locally detected comments and task changes | Native status; local read/archive | Activity is snapshot-based, not a native Notion notification feed |
| **Buzz** | — | Selected mentions and direct replies | Native read; local archive/snooze | Uses one externally authenticated Buzz CLI identity on the backend host |

All inbox connectors can attach bounded context when the underlying item still exists. Mission Control deliberately does not synthesize provider URLs into a universal **Open** action.

## Architecture

```mermaid
flowchart LR
  D[Hermes Desktop plugin\ndesktop/plugin.js] -->|namespaced REST| A[Hermes plugin API\n/api/plugins/mission-control]
  A --> S[MissionControlService]
  S --> M[Multica adapters]
  S --> L[Linear adapters]
  S --> N[Notion adapters]
  S --> B[Buzz CLI adapter]
  S --> C[(Profile-scoped config\nand local inbox state)]
```

The package has two halves:

- `desktop/plugin.js` is an uncompiled ESM Desktop plugin. It imports only `@hermes/plugin-sdk`, React, and `react/jsx-runtime`.
- `dashboard/api/` is a namespaced FastAPI backend loaded by Hermes from `dashboard/manifest.json`.

Each connection receives a stable local `connection_id`. Fan-out runs concurrently with a per-request bound, preserves connection attribution, and returns connector-scoped errors alongside healthy data. Full details are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Installation

### Recommended: Hermes Desktop install link

[Install Mission Control in Hermes](hermes://plugin/install?repo=niklaskie/hermes-mission-control&enable=1)

Hermes shows a confirmation dialog before installing either half of the plugin.

### CLI

```bash
hermes plugins install niklaskie/hermes-mission-control --no-enable
hermes plugins enable mission-control
hermes plugins doctor mission-control --ci
```

Restart the Hermes backend after enabling the Python plugin. Reload Desktop plugins from the command palette if the pane does not appear automatically.

For a split setup where Desktop and the Hermes backend run on different machines:

- install and enable the full package on the backend host;
- install `desktop/plugin.js` on the machine running Hermes Desktop under `$HERMES_HOME/desktop-plugins/mission-control/plugin.js`;
- restart only the backend instance that owns this plugin.

See the current [Hermes plugin documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins) and [Desktop Plugin SDK](https://hermes-agent.nousresearch.com/docs/developer-guide/desktop-plugin-sdk) for authoritative installation behavior.

## Configuration

Open Mission Control and select the settings action.

### Multica

Provide the server URL, workspace ID, and API key. If an existing Multica CLI configuration is available, Mission Control exposes it as an external fallback connection without copying or deleting those credentials.

### Linear

Provide a Linear personal API key. Mission Control validates the identity before persisting the connection. Saved keys are never returned to the Desktop UI.

### Notion

Provide a Notion integration token, load visible data sources, and select one task-like data source. Mission Control suggests mappings for title, status, assignee, priority, due date, and closed values. Mappings store stable property IDs where possible.

The integration must be explicitly shared with the selected data source. If an assignee property is mapped, Issues filters to the connected identity.

### Buzz

Buzz authentication remains external to Mission Control. The backend process must provide:

- `BUZZ_PRIVATE_KEY`
- `BUZZ_RELAY_URL`

Optional integration variables:

- `MISSION_CONTROL_BUZZ_CLI` — explicit Buzz executable path; otherwise `buzz` is resolved from `PATH`, then `~/.local/bin/buzz`.
- `MISSION_CONTROL_BUZZ_ENV_FILE` — path to an external key-value authentication file loaded only at runtime.

Mission Control stores only selected channel IDs and event types. It never copies the Buzz private key into its own configuration.

## Demo flow

Use a demo workspace or sanitized provider data. A clear 90-second walkthrough:

1. Open the Mission Control pane and show the four compact provider groups.
2. Expand one healthy connection and point out detected identity, health, and credential-preserving enable/disable.
3. Open **Issues**, filter to one provider, and show provider mark, issue key, project, assigned-by, priority, and due date.
4. Change one issue status and explain that the native provider status ID is used.
5. Mark the issue version **Read** and show that the issue remains visible because this acknowledgement is local only.
6. Open **Inbox**, mark one native notification read, and show it disappear from the unread queue.
7. Attach one issue or inbox item to chat and send a prompt that uses the one-time context.
8. Briefly show a partial-error state or disable one connection to demonstrate provider isolation.

No screenshots with real account data are committed to this repository. If you publish a screenshot, use synthetic identities, projects, notifications, and URLs.

## Security boundaries

- Mission Control runs inside the trust boundary of the configured Hermes backend. It does not add a second authentication layer to Hermes plugin routes.
- Linear, Notion, and plugin-managed Multica credentials are stored in `$HERMES_HOME/mission-control/config.json`. Writes are atomic; on POSIX systems the directory is `0700` and the file is `0600`. The file is protected by filesystem permissions, not application-level encryption.
- API responses, connector summaries, and UI state exclude credential fields.
- Configuration replacement is health-checked before existing access is overwritten.
- IDs and URLs are validated before provider calls. HTTP is accepted only for loopback development endpoints; remote URLs require HTTPS.
- Buzz credentials and the Multica CLI fallback stay in their external configuration sources.
- Status, read, and archive controls can mutate real provider state. The UI labels local-only actions explicitly.
- The public verification script rejects secret signatures, private hosts, absolute user paths, runtime data, forbidden internal documents, symlinks, and case-insensitive path collisions.

See [SECURITY.md](SECURITY.md) for reporting and deployment guidance.

## Known limitations

- Polling only: no webhooks or WebSockets. Issues and most inboxes refresh every 30 seconds.
- Notion activity detection has a five-minute floor, inspects at most 100 active tasks, and processes details in bounded batches. The first run seeds silently.
- One Notion task data source per connection.
- Buzz depends on a compatible external CLI and one backend-host identity; it is not a general Buzz account manager.
- Buzz connector tests use a fake CLI contract and do not prove compatibility with every deployed relay or CLI version.
- No OAuth, task creation/deletion, comments, assignee changes, cross-provider synchronization, offline task cache, or full-text search.
- Up to 100 tasks are requested per connection. Inbox fan-out is capped globally at 200 unread items.
- Provider APIs can evolve independently. Run the package checks against the Hermes and provider versions you deploy.
- Automated tests cover backend behavior, contracts, security checks, and structural Desktop behavior; they do not replace a visual smoke test in the packaged Desktop app.

## Development and verification

Tests use fake local HTTP servers and do not call real providers.

```bash
scripts/check.sh
```

The check runs:

1. the complete Python unit suite;
2. Python bytecode compilation;
3. Node ESM syntax validation for the Desktop plugin;
4. package identity, import, secret, private-data, and portability checks;
5. `hermes plugins doctor . --ci`.

## Project status

Mission Control is usable today but intentionally conservative: assigned issues, unread action queues, bounded context attachment, and explicit provider semantics. The project is pre-1.0 and the plugin manifest currently reports version `0.2.0`.

## License

[MIT](LICENSE)
