# Jira Board for Home Assistant

[![Marketplace: custom repository](https://img.shields.io/badge/Marketplace-Custom-41BDF5?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)
[![Release](https://img.shields.io/github/v/release/skornehl/ha-jira-board?style=for-the-badge&color=6366F1)](https://github.com/skornehl/ha-jira-board/releases)
[![Home Assistant 2026.1+](https://img.shields.io/badge/Home%20Assistant-2026.1%2B-18BCF2?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Checks](https://img.shields.io/github/actions/workflow/status/skornehl/ha-jira-board/validate.yml?branch=master&style=for-the-badge&label=checks)](https://github.com/skornehl/ha-jira-board/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/skornehl/ha-jira-board?style=for-the-badge&color=9333EA)](LICENSE)
![AI assisted](https://img.shields.io/badge/AI-assisted-8B5CF6?style=for-the-badge)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow?style=for-the-badge&logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/skornehl)

[Jira](https://www.atlassian.com/software/jira) is Atlassian's issue and
project tracker. This integration connects a **Jira Cloud** site (the
`*.atlassian.net` kind; Jira Server and Data Center are not supported) to
Home Assistant.

It gives you a live, drag-and-drop Kanban board for your Jira issues, right
inside Home Assistant - and it's a genuine **two-way sync**: dragging a card
between columns really transitions the underlying Jira issue via the REST
API, it's not a one-off import.

Each board column (`To Do` / `In Progress` / `In Review` / `Done`) is a
native `todo.*` entity, plus a small bundled Lovelace card
(`custom:jira-board-card`) that renders them as a real drag-and-drop board.
The card ships inside the integration and registers itself automatically
for browser use - no manual Lovelace resource needed there.

## Use cases

- A wall tablet or dashboard tab that shows what's in progress at home or in
  a small team, where you can also drag cards along instead of opening Jira.
- Household or home-lab chores tracked in Jira, shown next to the rest of
  your home, with a new card typed straight into the board.
- Automations on the board: a notification when something lands in
  `In Review`, or a morning summary of what's still open (see
  [Examples](#examples)).

## Installation

1. Add the repository and install "Jira Board":
   - **Home Assistant 2026.11 and later (Marketplace):** Settings →
     Marketplace → **Add from link**, enter `skornehl/ha-jira-board`, select
     **Add**, then open the repository and select **Install**. Repositories
     added from a link need a GitHub connection, also for finding updates.
   - **Before 2026.11 (HACS):** HACS → the three-dot menu (top right) →
     **Custom repositories**, add this repository's URL, category
     **Integration**, then install it
2. Restart Home Assistant if it asks for it (always with HACS)
3. Settings → Devices & Services → **Add Integration** → search "Jira Board"

### "Configuration error" in the Companion App

The auto-registration above uses `add_extra_js_url`, which loads fine in a
browser but has been observed *not* loading in the iOS/Android Companion
App's WebView, showing a bare "Configuration error" with no further detail
on the card instead. If that happens, add the card as an explicit Lovelace
resource once (this is the same mechanism every other bundled or Marketplace
card in a Home Assistant install typically uses, and works reliably everywhere
including the Companion App):

Settings → Dashboards → ⋮ (top right) → **Resources** → **Add Resource**
→ URL: `/jira_board_static/jira-board-card.js` → Resource type: **JavaScript
Module**.

You only add it once: at every start the integration moves that resource
to the current card version (`?v=` on the URL), so the app doesn't keep an
old card after an update. Resources defined in YAML are left alone.

## Setup

You'll need a classic Atlassian API token (**not** an OAuth app token) -
create one at <https://id.atlassian.com/manage-profile/security/api-tokens>.

The config flow is three steps:

1. **Credentials**
   - **Jira site URL**: the address of your site, e.g.
     `https://your-site.atlassian.net`.
   - **Email**: the email address of your Atlassian account.
   - **API token**: the token from the link above.
2. **Projects** - a multi-select list of every project your account can see,
   fetched live from Jira (nothing to type/guess) - pick which ones the
   board should pull issues from.
3. **Default project** - which of the projects picked in step 2 a *brand
   new* card typed directly on the board gets created in.

One entry is one site and account; add the integration again for another.

### Changing it later

- **Projects and default project**: the integration's **Configure** button
  (Settings → Devices & Services → Jira Board → Configure). The same live
  project picker as in the setup; the board reloads right away.
- **API token**: when Jira rejects the token, Home Assistant asks for a new
  one (a "Reauthenticate" notice on the integration). To replace it before
  that, use **Reconfigure** from the entry's ⋮ menu. The site and email can
  only change in spelling there: a different site or account is a new entry.

## Entities

Each entry creates one service device, named after the entry ("Jira Board"),
with four `todo` entities, one per column:

| Entity | Column (Jira status) |
|---|---|
| `todo.jira_board_to_do` | `To Do`, plus every issue whose status isn't one of the other columns |
| `todo.jira_board_in_progress` | `In Progress` |
| `todo.jira_board_in_review` | `In Review` |
| `todo.jira_board_done` | `Done` (resolved in the last 14 days) |

Entries set up with version 1.13 or older keep their entity IDs `todo.to_do`,
`todo.in_progress`, `todo.in_review` and `todo.done`; rename them in the
entity settings if you like.

The state of each entity is the number of open items in it. Each item is
one issue, its text `KEY  summary` (e.g. `HA-12  Fix the thing`); the item's
description is a small JSON object with the project, Epic, priority, due
date, assignee and labels, which the card reads. Each entity also carries
the attributes `all_epics` (the Epics of the tracked projects) and
`all_priorities` (the site's priorities, icons included) for the card; they
are not written to the recorder.

## Actions

The card's detail popup uses these actions; you can call them from scripts
and automations too. `issue_key` is an issue key such as `HA-42`; anything
else is rejected. `board_entity_id` is optional: one of the board's `todo`
entities, to pick the entry when you have more than one (without it, the
first loaded entry is used).

### `jira_board.get_issue`

Returns the details of one issue (call it with a response variable):
summary, status, type, project, assignee, reporter, priority, labels, due
date, created/updated dates, description and comments as HTML, a link to
the issue, and the users that can be assigned.

| Field | Required | Description |
|---|---|---|
| `issue_key` | yes | The issue, e.g. `HA-42`. |
| `board_entity_id` | no | See above. |

### `jira_board.update_issue`

Overwrites fields of one issue. Fields you leave out stay as they are.

| Field | Required | Description |
|---|---|---|
| `issue_key` | yes | The issue, e.g. `HA-42`. |
| `board_entity_id` | no | See above. |
| `summary` | yes | The new summary. |
| `description` | no | The new description as plain text (one paragraph per line); `""` clears it. Rich formatting in Jira is replaced. |
| `priority` | no | A priority name of the site, e.g. `Medium`. |
| `due_date` | no | `YYYY-MM-DD`; `""` clears it. |
| `assignee_account_id` | no | The Atlassian account ID of the new assignee; `""` unassigns. |
| `labels` | no | The full list of labels; `[]` removes all. |

### `jira_board.add_comment`

| Field | Required | Description |
|---|---|---|
| `issue_key` | yes | The issue, e.g. `HA-42`. |
| `board_entity_id` | no | See above. |
| `comment` | yes | The comment as plain text. |

The standard `todo` actions work on the columns as well: `todo.add_item`
creates an issue (or moves one, see [How the sync works](#how-the-sync-works)),
and `todo.update_item` with `status: completed` moves an issue to `Done`.
When Jira refuses a move or a new issue, the action fails with the reason.

## Adding the board to a dashboard

```yaml
type: custom:jira-board-card
columns:
  - entity: todo.jira_board_to_do
    title: To Do
  - entity: todo.jira_board_in_progress
    title: In Progress
  - entity: todo.jira_board_in_review
    title: In Review
  - entity: todo.jira_board_done
    title: Done
# Optional:
group_by_epic: false        # start grouped into swim lanes, one per Epic
project: HA                 # default filter - handy for one dashboard tab per project
# projects: [HA, OPS]        # (or a fixed set instead of a single default)
card_id: my-board            # explicit key for the persisted UI state (see below);
                              # auto-derived from columns/project if omitted
```

Use your own entity IDs (Settings → Entities); entries from 1.13 or older have
`todo.to_do` and so on.

### Multiple boards (one dashboard tab each)

Nothing special needed - this is just normal Lovelace behavior, since each
board is a single, independent card. Give the dashboard one **view** (tab)
per board, each with its own `project` (or `projects`) filter, its own
`card_id`, and `panel: true` so that board gets the full tab width to
itself - exactly like the single-board setup above, just repeated once
per project:

```yaml
views:
  - title: House
    path: house
    icon: mdi:home-outline
    panel: true
    cards:
      - type: custom:jira-board-card
        card_id: board-house
        project: HOUSE
        columns: &columns
          - entity: todo.jira_board_to_do
            title: To Do
          - entity: todo.jira_board_in_progress
            title: In Progress
          - entity: todo.jira_board_in_review
            title: In Review
          - entity: todo.jira_board_done
            title: Done
  - title: Operations
    path: ops
    icon: mdi:cog-outline
    panel: true
    cards:
      - type: custom:jira-board-card
        card_id: board-ops
        project: OPS
        columns: *columns
  - title: Network
    path: ha
    icon: mdi:router-wireless
    panel: true
    cards:
      - type: custom:jira-board-card
        card_id: board-ha
        project: HA
        columns: *columns
```

Each card keeps its own group-by-epic/collapsed-lanes/project-filter state
in `localStorage` (scoped by `card_id`), completely independent of the
others - and since it's the only card on its tab, `panel: true` gives it
the full available width (a **Panel** view only ever supports a single
card - HA shows a warning if you configure more than one there).

If you'd rather have several boards stacked/side by side on the *same*
tab instead of separate tabs, that also works - just put multiple
`custom:jira-board-card` entries under one view's `cards:` instead of
spreading them across views, and drop `panel: true` from that view (only
supports one card). On the default **Masonry** view type the cards then
lay out side by side if the screen is wide enough, wrapping to a new row
otherwise; each board's own `.board { overflow-x: auto }` keeps a
4-column board usable even if squeezed into a narrower tile.

## Card features

- **Drag and drop** between columns moves the card instantly (optimistic
  update - the visual move happens immediately, the actual Jira sync runs
  in the background and reconciles on the next poll if anything goes
  sideways).
- **Sorted** ascending by issue number within each column (`HA-9` before
  `HA-21`), project key as the primary sort key.
- **Group by Epic** toggle in the toolbar turns the single row of columns
  into swim lanes, one per Epic plus a "Kein Epic"/"No Epic" catch-all.
  Purely a client-side layout choice - drag-and-drop works exactly the same
  across lanes. Epics get a lane even with zero cards currently on the
  board (e.g. a freshly created one) - the integration fetches the full
  Epic list for the configured project(s) separately, not just the ones
  inferable from issues actually on screen. Click a lane's title to
  collapse/expand it (shows its card count either way) - remembered per
  card instance the same way as the toggle and project filter below. Two
  more controls appear next to the toggle once it's on: **"Alle
  einklappen"/"Alle ausklappen"** to collapse/expand every lane currently
  on screen at once, and **"Leere Epics ausblenden"** to hide Epics with
  zero matching cards entirely instead of still giving them an empty
  lane. Subtasks (parented to a Story/Task rather than directly to the
  Epic) still land in the right lane - their *grandparent* Epic is
  resolved too, not just a direct parent.
- **Priority, due date, assignee and labels** show directly on each card:
  the issue's own priority icon next to its key, its assignee's avatar,
  its due date (if set, in red once overdue), and its labels as small
  chips. All editable from the details popup - see below.
- **Epic color** - each Epic gets a stable accent color (hashed from its
  key, purely a client-side visual aid, no Epic-to-color mapping exists
  in Jira to fetch) on its cards' left border, so a card's Epic is
  recognisable at a glance even in the *ungrouped* view.
- **Project, assignee and label filters** in the toolbar, plus the
  **search box** (matches ticket key and text). In Group by Epic view, a
  lane only stays visible if at least one of its cards matches any active
  filter/search - the Epic itself doesn't need to match, only something
  inside it.
- The Epic toggle, the project filter, which lanes are collapsed, and
  "Leere Epics ausblenden" are all **remembered** across page reloads and
  HA restarts (`localStorage`, scoped per card instance); the search box
  and the assignee/label filters are intentionally not - "quick look"
  filters rather than a structural choice about the dashboard tab.
- **Click a card** to open a details popup - summary, status, project,
  priority, assignee, reporter, labels, due date, created/updated dates,
  and the full description (rendered the same as Jira shows it), plus a
  link to open the issue directly in Jira. Fetched live on click (not
  cached from the board's own poll, which only carries the handful of
  fields the board itself needs), so it's always current. A drag-and-drop
  move doesn't trigger it - only a plain click.
- **Edit** (✎ button in the popup) lets you change summary, description,
  priority, due date, assignee, and labels right there, written straight
  back to Jira. Priority and assignee are dropdowns of this Jira site's
  actual configured priorities/assignable users for that issue's project
  (fetched live, not a hardcoded guess); labels are a plain comma-
  separated text field. The description you see is Jira's own rendered
  HTML, not the original source - editing converts it to plain text, so
  rich formatting (bold, links, lists, ...) becomes plain paragraphs *if
  you actually touch that field*. Only editing the other fields leaves
  the description completely untouched, formatting included - the card
  only ever re-sends the description if you actually edited it.
- **Comments** show in the popup, and you can add your own - plain text
  only, no rich-text editor.
- **"+ Aufgabe hinzufügen"** input at the bottom of every column creates a
  brand new Jira issue directly from the board (see below for which
  project it lands in). Typed inside a specific Epic's lane (Group by
  Epic view), the new issue is linked to that Epic from the start
  instead of landing in "Kein Epic" - typed in the ungrouped view or in
  the "Kein Epic" lane itself, it's created without one, same as before.

## Examples

Notify when a card lands in review:

```yaml
triggers:
  - trigger: state
    entity_id: todo.jira_board_in_review
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.state | int(0) > trigger.from_state.state | int(0) }}"
actions:
  - action: notify.mobile_app_phone
    data:
      message: "{{ trigger.to_state.state }} Jira issue(s) waiting for review"
```

A morning summary of the open cards:

```yaml
triggers:
  - trigger: time
    at: "07:30:00"
actions:
  - action: todo.get_items
    target:
      entity_id: todo.jira_board_to_do
    data:
      status: needs_action
    response_variable: open
  - action: notify.mobile_app_phone
    data:
      message: >-
        {{ open['todo.jira_board_to_do']['items'] | map(attribute='summary') | join(', ') }}
```

Add an issue from a script, e.g. behind a button:

```yaml
action: todo.add_item
target:
  entity_id: todo.jira_board_to_do
data:
  item: Replace the water filter
  description: HA   # project key; without it the default project
```

Comment on an issue:

```yaml
action: jira_board.add_comment
data:
  issue_key: HA-42
  comment: Done from Home Assistant
```

## How the sync works

- **Poll → board**: every 120 seconds the integration runs one JQL search
  across your configured projects and rebuilds each column's item list from
  the issues' current status. The Epics and the site's priorities are
  fetched on the same poll. After a change from Home Assistant (a move, a
  new card, an edit in the popup) it polls right away. If Jira can't be
  reached, the four entities become unavailable until the next successful
  poll; if Jira rejects the API token, Home Assistant asks for a new one.
- **Board → Jira**: dragging a card is implemented as removing it from the
  source column's `todo` list and re-adding it to the target column's list.
  The integration recognises this because every card's visible text is
  written as `"KEY  summary"` (e.g. `"HA-12  Fix the thing"`) - on re-add,
  it looks up the leading key, and if it already knows that issue from a
  *different* column, it calls Jira's transitions API to move it for real
  (the workflow's actual transition ID is resolved dynamically per issue,
  never hardcoded, since it varies by project/workflow).
- **New cards**: typing a new card with no recognisable `KEY` prefix creates
  a brand new Jira issue (type `Task`). It lands in whichever *single*
  project the card's filter is currently set to, or the config's
  `default_project` if the filter is on "Alle"/"All".
- **Checking a card off**: marking an item complete (the checkbox, not a
  drag) transitions the issue straight to `Done`.
- **Refused moves**: if the workflow doesn't allow a move, the action fails
  with that reason (the frontend shows it) and the card goes back to the
  column Jira has it in.
- **Deleting a card**: intentionally a no-op against Jira. A drag-move is
  implemented as delete-then-create with no reliable way to tell that apart
  from someone removing a card outright, and auto-closing an issue on a
  guess is worse than a card that reappears after the next refresh (nothing
  is ever silently lost - the coordinator's next poll is always the final
  source of truth). Delete the issue in Jira itself if you really mean it.

## Columns / workflow

Columns are currently fixed to `To Do`, `In Progress`, `In Review`, `Done`
(`const.py: COLUMNS`) - the union of statuses seen across the projects this
was built against. If your project's workflow doesn't offer one of these as
a valid transition target from a given issue's current state, Jira will
reject the move and the card snaps back on the next refresh. Editing
`COLUMNS`/`COLUMN_SLUGS` in `const.py` to match your own workflow is
currently a fork-it-yourself change, not a config option.

## Known limitations

- Single Jira Cloud site per config entry (add the integration again for a
  second site).
- The toolbar (search, project filter, group-by-epic toggle) scrolls away
  with the rest of the board on a tall view instead of staying pinned -
  a "sticky" version was tried and abandoned (see git history around
  1.7.1-1.7.4) after failing in both a Panel view (`panel: true`) and the
  default Masonry view, and once breaking the "add task" input along the
  way. Something in HA's own card-wrapper layout (outside this card's own
  shadow DOM, so unreachable from its CSS) appears to block
  `position: sticky` regardless of view type - not investigated further.
- Summary, description, priority, due date, assignee and labels can all
  be edited from the details popup (see Card features above), and you
  can add a comment - reporter is still read-only (Jira itself doesn't
  let you change who reported an issue after the fact either).
- `Done` issues older than 14 days drop off the board (`const.py:
  DONE_RETENTION_DAYS`) so it doesn't accumulate forever.
- The integration icon (`brand/icon.png`) shows on Home Assistant 2026.3
  and newer. Older versions (down to the minimum 2026.1) work the same but
  show the generic placeholder icon.

## Troubleshooting

- **"Configuration error" on the card in the Companion App**: add the card as
  a dashboard resource, see
  [above](#configuration-error-in-the-companion-app).
- **"Reauthenticate" on the integration**: Jira rejected the API token
  (revoked or expired). Create a new token and enter it there. If Jira keeps
  refusing a correct token, log in to the site once in a browser: after
  several failed logins Atlassian asks for a CAPTCHA and blocks API logins
  until then.
- **A card snaps back after a drag**: the project's workflow has no
  transition from the card's status to that column. The error message says
  so; move it in steps Jira allows, or adjust the workflow.
- **Something else**: download the diagnostics (Settings → Devices &
  Services → Jira Board → ⋮ → Download diagnostics). They contain the
  settings and counts, no token, site, email or issue content.

## Removal

1. Remove the card (`custom:jira-board-card`) from your dashboards and, if
   you added it, the dashboard resource `/jira_board_static/jira-board-card.js`
   (Settings → Dashboards → ⋮ → Resources).
2. Settings → Devices & Services → Jira Board → ⋮ → **Delete**.
3. Uninstall it in the Marketplace (or in HACS) and restart Home Assistant
   (until then the card's file is still served).
4. Revoke the API token at
   <https://id.atlassian.com/manage-profile/security/api-tokens> if you don't
   use it elsewhere.

## License

MIT, see [LICENSE](LICENSE).

## Support

If this saves you time, you can [buy me a coffee](https://buymeacoffee.com/skornehl).
