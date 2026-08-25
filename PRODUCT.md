# Product scope

## Promise

Mission Control is a Hermes Desktop pane with two focused surfaces:

- **Issues**: open work assigned to the connected identity in Multica, Linear, and one mapped Notion task data source.
- **Inbox**: unread actionable events from Multica, Linear, Notion, and Buzz.

It is a cockpit, not a replacement for the provider products.

## Current behavior

- One normalized issue list with provider filters.
- Provider-native task status changes.
- Separate unread inbox with provider-specific read/archive/snooze semantics.
- One-time issue or inbox context attached to the next Hermes prompt.
- 30-second Desktop polling, manual refresh, and connector-level failure isolation.
- Multiple isolated API-backed connections per issue provider.
- Local issue-version acknowledgement without changing provider task state.

Issues intentionally show **Assigned by** instead of Assignee because the list contains only work assigned to the connected identity. Each row keeps provider, issue key, project, creation date, title, priority, due date, and current status visible in a compact hierarchy.

Inbox is an action queue, not notification history. Items already read at the provider or locally acknowledged are excluded from the shared queue.

## Provider-specific boundaries

- Multica and Linear expose native issue, read, and archive mutations.
- Notion activity is inferred from bounded snapshots of one configured task source; read and archive are local.
- Buzz ingests only explicitly selected channels and mention/direct-reply event types through an externally authenticated CLI identity. Read is native; archive and snooze are local.
- Source URLs are retained for validated context but are not exposed as a universal Open action.

## Explicitly out of scope

OAuth, unrestricted communication ingestion, webhooks, WebSockets, multiple Notion sources per connection, task creation or deletion, comments, assignee changes, cross-provider synchronization, offline task storage, and full-text search.
