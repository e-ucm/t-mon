# ADR 0028: Per-user dashboard persistence and revision history

## Status

Proposed

## Context and Problem Statement

Dashboard changes currently live in the active Dash session and are not reliably
persisted to a durable, session-specific user dashboard file. Users need page,
graph, and filter changes to survive reloads, and need a way to recover from
unwanted edits by restoring a prior dashboard version.

The persisted state must be isolated by simlet, session, user, and dashboard. It
must not overwrite the packaged default dashboard definition or another user's
configuration.

## Decision Drivers

1. Persist dashboard changes across application reloads.
2. Keep each dashboard's data isolated by simlet, session, username, and dashboard ID.
3. Retain bounded revision history and support restoring an earlier revision.
4. Ensure interrupted writes do not corrupt the latest dashboard or its history.
5. Preserve compatibility with existing dashboard JSON files and configurations.

## Decision

### Per-user dashboard file

The active dashboard is stored at:

```text
/mnt/tmon-dashboards/simlets/<simlet-id>/sessions/<session-id>/users/<username>/<dashboard-id>.json
```

The simlet ID, session ID, authenticated username, and dashboard ID are taken
from the active application context. Path components must be validated before
constructing the destination; user-provided values must not be allowed to escape
the configured dashboard root.

The dashboard JSON contains the dashboard's custom pages, page names and icons,
graphs, filters, and applicable layout/configuration state. The file is loaded
when opening its dashboard. If no file exists yet, the application initializes
the dashboard from the applicable defaults. The packaged default dashboard
definition remains read-only and is not a persistence target.

### Automatic persistence

After each successful operation, save the resulting dashboard state to its
per-user dashboard file:

- Add or edit or remove a page.
- Add or edit or remove a graph.
- Add or edit or remove a filter.

Cancelled or invalid operations do not create a saved change. Page editing must
preserve values as the user changes them; opening the editor may prefill a page's
name and icon, but unrelated control changes must not reset the name currently
being edited.

### Revision history and reverts

Before replacing an existing dashboard file, preserve its current contents as a
revision associated with that dashboard's simlet, session, user, and dashboard
ID. Keep at most `MAX_HISTORY_PER_DASHBOARD` revisions. When adding a revision
would exceed this limit, delete the oldest revision first.

Reverting to a revision restores that revision's dashboard contents to the
active JSON file. Before applying a revert, preserve the current active file as
a revision so the revert itself can also be undone. Revisions are isolated to
the same dashboard identity and cannot be applied across users, sessions, or
dashboards.

### Safe writes and failures

Validate a dashboard state before persistence. Save the new file atomically by
writing a temporary file in the same directory and replacing the active file.
Create the required directory tree as needed. Revision snapshots must also be
written safely and retained according to `MAX_HISTORY_PER_DASHBOARD`.

If writing the active file or revision fails, report the failure clearly and do
not report the change as persisted. A failed operation must not leave a partial
active JSON file. The in-memory change may remain available to the current
session, but the user must be told that it was not saved.

## Alternatives Considered

- **Overwrite the packaged default dashboard definition:** rejected because it
  would mix user data with deployment defaults and could affect other users.
- **Use one shared dashboard file per session:** rejected because users need
  independently editable dashboards.
- **Keep unbounded revisions:** rejected because history could consume unlimited
  disk space; retain a configurable per-dashboard maximum instead.
- **Write directly to the active JSON file:** rejected because a process failure
  could truncate or corrupt the only saved dashboard.

## Consequences

- Dashboard state is durable and independently scoped to a user and dashboard.
- Storage requires a writable `/mnt/tmon-dashboards` mount and enough space for
  active files and bounded history.
- The persistence layer must validate IDs, usernames, dashboard structure, and
  revision ownership.
- Automatic saves add filesystem work after each successful edit.
- Reverting creates a new revision, allowing the revert to be reversed.
- Existing JSON files must remain readable; missing fields receive compatible
  defaults during load.

## Validation and Testing

Tests should verify:

- The exact storage path and path-component validation.
- Persistence and reload of page, graph, and filter additions and edits.
- Isolation across simlets, sessions, usernames, and dashboard IDs.
- Revision creation before replacement and before revert.
- Pruning the oldest revision when `MAX_HISTORY_PER_DASHBOARD` is exceeded.
- Revert behavior, including undoing a revert.
- Compatibility with existing dashboard JSON files.
- Atomic-write and revision failures leave existing files intact and return a
  visible error.

## See Also

- [ADR 0015: Dashboard configuration import and export](0015-dashboard-configuration-import-export.md)
- [ADR 0025: Multiple dashboards per session and user assignment](0025-multiple-dashboards-and-session-comparison.md)
- [ADR 0027: Filter editor and JSON persistence](0027-filter-editor-and-json-persistence.md)
