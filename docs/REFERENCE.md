# Bravamail reference (feature notes)

Moved out of `CLAUDE.md` so every agent request does not pay to load it. Read the section you need; `CLAUDE.md` lists them.

## Architecture

**Security — never commit secrets.** `packaging/google_client.json` (the bundled Google OAuth client) is git-ignored and must **never** be committed. The git-ignored entry is on line 23 of `.gitignore`; the companion `packaging/google_client.example.json` holds only placeholders. Committing the real file would expose the OAuth client secret in git history. Use `$BRAVAMAIL_GOOGLE_CLIENT_JSON` to point to a copy outside the repo if you need to supply it in CI. The same rule applies to any credentials file: always git-ignore secrets before creating them locally, and scan staged diffs before committing.

- **`src/ui/`** — the PySide6/Qt front end (`python -m src.app`). Everything user-facing.
- **backend** — `src/search` (IMAP), `src/send` (SMTP), `src/calendar`, `src/cleanup`
  (spam), `src/rules` (mail-rule model + engine), `src/export` (mbox archive),
  `src/accounts`, `src/settings`, `src/ai` (bring-your-own-key assistant).
  **GUI-toolkit-free** — keep it that way. The UI consumes it; it never imports from
  `src/ui/`.
- Every blocking backend call from the UI goes through `src.ui.async_task.run_async`
  (QThreadPool). Never call IMAP/SMTP/HTTP on the Qt event-loop thread.
- User-facing error text always goes through `src.ui.errors.friendly_error(exc, doing=…)`
  / `error_title(exc)` — never `str(exc)`, `f"{exc}"` or `type(exc).__name__` in a
  dialog / status bar. Backend exceptions (`ImapConnectionError`, `SmtpSendError`, …)
  carry plain-language messages with no `[Errno N]` blobs so `friendly_error` can pass
  them through; keep them that way.
- Cyclic GC is disabled at startup and driven from a main-thread `QTimer`
  (`src/ui/app.py::_install_main_thread_gc`) — otherwise a worker thread can run a
  QWidget's C++ destructor and crash the process. Don't re-enable automatic GC.
- Pure, toolkit-free logic that needs tests lives outside the widgets:
  `src/rules/engine.py` (rule matching), `src/ui/inbox_views.py` (focused-inbox rules),
  `src/ui/sender_rules.py`, `src/ui/palette.py` (colours -- `resolve(..., custom_bg=,
  custom_fg=)` overrides the *default* theme's content surface / text from
  `Settings.custom_bg` / `custom_fg` (Settings → General → Background / Text). A valid
  `custom_bg` is always honoured: its luminance (`readable_on`) picks light-vs-dark mode
  so **every** derived role (`chrome`/`recessed`/`elevated`/scrollbars/semantic hues)
  follows, and the text is `custom_fg` when AA-legible on it else an auto-derived
  readable ink. `custom_fg` alone recolours text vs the theme surface when it clears
  large-text AA. Only junk hex / a curated theme is ignored.
  `readable_on(hex)` → black-or-white), `src/ui/formatting.py`,
  `src/ui/calendar/week_layout.py`, `src/ui/contacts.py`,
  `src/ui/command_palette.py` (`fuzzy_score`/`rank`),
  `src/ui/help_window.py` (`help_topics()` — the in-app Help articles, built from the
  rule model / focused-inbox tables so they can't drift),
  `src/ui/pins.py` / `src/ui/snoozed.py` / `src/ui/outbox.py`
  (`snooze_presets()` / `send_later_presets()` + the local stores).
- **Date grouping** — `src/ui/date_buckets.py::bucket(when, now)` (pure) → `(rank, label)`
  (Today / Yesterday / This Week / This Month / This Year / Last Year / `<year>`).
  `MessageRowDelegate` paints an Outlook-style header band (`_HEADER_H`) above the first
  row of each bucket and adds that to its `sizeHint`; `_bucket_header(index)` peeks at the
  previous sibling to detect a boundary. Pinned rows form their own leading **"Pinned"**
  bucket (the first pinned row gets that header, later ones in the same run get none) --
  no date-rank lookup for them, since a pin overrides date order entirely; the first
  unpinned row after a pinned run always starts a fresh Today/Yesterday/… bucket even if
  its rank matches nothing before it. It's per-paint, so
  the model's incremental-diff fast paths are untouched — no fake header entries.
  `MessageListPane.set_date_grouped(pref)` + `show_rows(..., dated=)` gate it to folder
  listings (not search); `Settings.group_by_date` (default on), **View → Group by Date**
  toggle (`MainWindow._toggle_group_by_date`), and a Mail-settings checkbox. The view
  drops `setUniformItemSizes` while it's on.
- `group_by_conversation` (`src/search/threading.py`) sorts by `received_at` through
  `_received_at_key`, which normalizes a naive datetime to UTC-aware before comparing —
  real cached rows can mix naive and tz-aware `received_at` values (an older cache write,
  or a Date header that parsed without an offset), and comparing them directly raises
  `TypeError: can't compare offset-naive and offset-aware datetimes`, which used to abort
  the whole folder-list repaint (every folder showed empty; only Overview, which doesn't
  group by conversation, kept working). Same normalization idiom as
  `cleanup/aggregate._ensure_utc_aware` — any other code that sorts/compares message rows
  by a raw datetime needs the same guard.
- `MessageListModel.set_rows` (`src/ui/message_model.py`) **diffs** the incoming
  entry-key sequence (a group's key is its latest message's `(folder_raw, uid)`) against
  the current one — an identical page (the common sync result) emits only `dataChanged`;
  anything partial (new mail at the top, a vanished message, a reply floating a thread up,
  the oldest rows sliding off a fixed-size window, a page-append that merges threads) is a
  `difflib`-derived edit script of `beginInsertRows` / `beginRemoveRows` calls (`_row_ops`
  — a moved row is a delete + a re-insert). **Works the same with conversation grouping
  on.** Only a grouping toggle, pinned rows present, or a listing that barely overlaps the
  current one (a folder switch, a wholesale reorder — `_row_ops` returns `None`) hits
  `beginResetModel`. `MessageListPane.show_rows` wraps it in `_keep_selection()` so a
  reset can't drop the cursor. This is why the list doesn't flash on a poll or a folder
  switch.
- **How `MailListController.load_folder` sizes a fetch** — the deeper rows of a folder
  are already in the cache, so nothing re-fetches the whole span synchronously:
  - **Folder-open** (`reset` & not `background`) of a deep folder: the cache-first
    preview paints the **full cached depth** (`load_page(min(folder_count, _BROWSE_TARGET))`
    — local sqlite, instant), then one **top-`_PAGE_SIZE`-page** live fetch that
    `_merge_top`s over it. `_row_ops` diffs; no reset. ~600 ms later a background
    `deep=True` pass re-fetches the whole span once and runs `reconcile_head` across it
    (the drift-catcher for deletes made on another device below the top page) — silent.
    A shallow folder just fetches one page + progressive-fills as before.
  - **Background poll**: fetch **only the top `_PAGE_SIZE` page** and `_merge_top` it over
    the rows already in the model (new mail, top-window expunges); everything below the
    fetched window is kept untouched. Every `_POLL_FULL_EVERY`-th tick (12) re-fetches the
    whole span + `reconcile_head` instead. `on_page` keeps `rows` (the fresh page —
    drives scan / autorun / new-mail) separate from `display` (merged — drives
    `show_rows` / `_before_uid`); no progressive fill on a merge. A short page
    (`< _PAGE_SIZE`) means the whole folder was seen, so there's no tail.
  - **`load_more`** (`not reset`): one `_PAGE_SIZE` page from `_before_uid`, appended.

  The old behaviour — every folder-open and every poll re-fetched `min(folder_count,
  _BROWSE_TARGET)` headers, then (originally) re-paged them one `append_rows` /
  `beginResetModel` at a time — was the list flicker, and later the "Overview → Inbox is
  slow" (400-header fetch + full re-classify on the click).
- **Local removals win the race with the server.** `MainWindow._pending_removals`
  (`{(account, folder_raw, uid): monotonic deadline}`, `_REMOVAL_TTL` 180 s) tombstones
  a message the moment it's moved/deleted/snoozed locally — `_note_removed(pairs)` records
  it *and* evicts it from `_cache` (`MailCache.forget`) + `_index` (`SearchIndex.forget`).
  Every page load funnels through `_on_page` → `_strip_removed(folder_raw, rows, retire=…)`,
  which drops still-listed tombstoned uids before the model sees them (so a poll that
  races the server's expunge can't flash them back) and, on a fresh live first page
  (`retire=True`), clears tombstones the server has caught up on. `_check_inbox_for_new_mail`
  filters the same way before `save_page` / new-mail notify; `_do_undo` clears the
  tombstones it's reversing.
- **A delete made elsewhere** (another device, webmail) leaves no tombstone here, so a
  live fetch of a folder's head also runs `MailCache.reconcile_head(account, folder_raw,
  live_rows)` — it deletes cached summaries whose uid is within the fetched range but
  absent from the fetch (expunged), and returns them so the caller evicts them from
  `SearchIndex` too. Rows older than the fetched window are left alone. Without this the
  cache only ever grows (`save_page` is insert-only) and the preview / Overview-cache
  fallback would paint deleted mail back. Called from `on_page` (live head), the Overview
  inbox fetch, and `NewMailNotifier.check_inbox`.
- `MessageListPane` switcher segments are `all / direct / newsletters / notifications`
  (`_VIEWS`). `select_view(key)` points it at one (no-op if the focused inbox is off);
  `MainWindow._on_folder_selected` calls `select_view("direct")` whenever you navigate
  to the account's inbox, so the Inbox always opens on Direct. A poll / `_load_folder`
  never touches the segment — only an explicit folder navigation does. **The switcher
  and its filtering are Inbox-only** — `_on_folder_selected` calls
  `message_list.set_folder_is_inbox(folder == inbox)`, which hides the segmented control
  and forces the proxy view to `"all"` on Sent / Drafts / a custom folder (where nothing
  is "addressed to me", so `"direct"` would silently hide every message).
- **Sidebar folder tree current-item vs. Overview/Calendar/Tasks** — `Sidebar.select_folder_raw(account, raw, by_user=)` /
  `_AccountBlock.select_folder_raw(raw, set_current=)` only move the tree's real Qt
  `currentItem` when `by_user` (equivalently `set_current`) is true. A *silent* repoint
  (`by_user=False`, e.g. `AccountSessionManager._on_connected` auto-selecting the inbox on
  connect, gated by the `mail_pane_visible` callback passed into it) must NOT move it while
  Overview/Calendar/Tasks is the visible surface — Qt's `currentItemChanged` doesn't fire
  when a later real click lands on a row that's already `currentItem`, so a silent claim
  quietly swallows the next click and the user is stuck on that other view, unable to
  click back into Mail. Every call site that *does* want the switch-away-from-Overview
  behavior (the sidebar tree's own clicks, tray/menu "open this folder" actions, jumping
  to a message from Overview) already passes `by_user=True`.
- **Overview "Inbox unread" tally is clickable** — the total row in `_glance_card`
  (`src/ui/overview_pane.py`) is a `_ClickRow` (`_kv_click`, not the plain `_kv` the
  per-account breakdown rows still use) emitting `OverviewPane.unread_tally_clicked`.
  `MainWindow._show_unread_inboxes` → `MailSearchController.show_unread_inboxes`: a
  **live IMAP `UNSEEN` search** (`SearchCriteria(read_status="unread")` via
  `_search_across_accounts`) scoped to just each connected account's **Inbox** — not the
  local FTS index, which doesn't filter on read state, and not "every folder" the way the
  search box's `global` scope does. Leaves Overview for the mail pane first if that's
  where the click came from.
- **Reading pane remembers the last-opened message per folder** —
  `MainWindow._last_opened_by_folder: {(account, folder_raw): uid}`, written by
  `MessageOpener._remember_last_opened` every time a message lands in the *docked*
  reading pane (`show_message` / `show_conversation`'s newest member; opening a message
  in its own `MessageWindow` doesn't count). `_on_folder_selected` arms
  `MainWindow._awaiting_reading_restore = True` right before `_load_folder(reset=True)`;
  `MailListController._restore_last_opened` (called after `show_rows` in both the
  cache-first preview and the live page of `on_page`, whichever fires first) consumes the
  flag exactly once — reopening the remembered uid if it's still among the folder's rows,
  else `reading.show_empty()`. Only `_on_folder_selected` ever arms the flag, so a
  background poll of the folder already on screen (also a `reset=True` `on_page`) never
  re-fires it and can't yank the pane away from whatever you're currently reading.
  **`w._pending_open: (account, folder_raw, uid) | None`** rides the same arm/consume
  cycle but wins over the ordinary last-opened uid when it matches — this is how
  Overview's digest and a Task's "Open email" link jump to *that specific* message
  (`OverviewController.open_overview_message` sets it, then calls
  `sidebar.select_folder_raw(..., by_user=True)` to trigger the normal folder-switch
  arm). It used to instead guess a fixed `QTimer.singleShot(400, ...)` delay before
  looking for the row — silently doing nothing if the folder's rows hadn't arrived by
  then (a slow network, or a folder never opened yet this session). Reusing the real
  "wait for these rows" plumbing instead of guessing a timeout fixed it for good.
- **Per-row hover actions** — `MessageRowDelegate` paints a right-aligned icon toolbar
  (archive / trash / read-toggle / flag / pin) when a row has `State_MouseOver`;
  `MessageRowDelegate.action_rects(rect)` is the shared geometry. `_MessageListView`
  (a `QListView` subclass in `message_list.py`) hit-tests press+release against those
  rects and, on a hit, emits `MessageListPane.row_action_requested(entry, key)` instead
  of selecting/opening the row (also suppresses the double-click). `MainWindow._on_row_action`
  routes to `_move` (archive/trash, with the auto-advance), `_set_flag` (read/flag) or
  `_pin_message_ids` (pin) against **that row's** members only — `_entry_pairs(entry)`,
  not the selection.
- **Docked opens are ordered (BRAV-34)** -- `MessageOpener._open_seq` is bumped on every
  docked `open_entry`; a fetch that finishes after a newer open started is dropped, so a
  slow folder-switch restore can't overwrite a message you clicked since. Tests waiting for
  "message X shown" must also check the pane isn't on its empty/loading page, because
  `ReadingPane._row` keeps the previous message while loading.
- **Single-key shortcuts (`src/ui/actions.py`) need focus in the right subtree, not
  just "the window is active".** `Actions` builds two groups: `_GLOBAL` (Meta combos,
  window-wide) and `_LIST` (bare letters — j/k/e/r/u/s/p/z/v/reply/reply_all/forward —
  `WidgetWithChildrenShortcut`, so they don't fire while typing in the search box).
  `_LIST` actions are added to **every** widget passed into `Actions(window,
  *list_widgets)`, currently `message_list` and `reading` — added to just
  `message_list` used to mean R/A/F/E/U/S/P/Z/V silently stopped firing the moment
  focus moved into the reading pane, i.e. exactly when you're looking at the message
  you'd want to act on ("reply doesn't work" with no error, just nothing happening).
  The reading pane has nothing editable in it (a read-only `QTextBrowser` body), so
  adding it can't reintroduce the "typing r into a text field" hazard the scoping
  exists to prevent in the first place. A popped-out `MessageWindow` has no `Actions`
  of its own at all — only its Reply/Reply All/Forward buttons work there, not the
  letter shortcuts; that's a separate, pre-existing gap, not part of this fix.
- Qt tests run headless via `tests/conftest.py` (sets `QT_QPA_PLATFORM=offscreen`).
- The customtkinter/Tk UI that used to live in `src/gui/` was removed in the Qt rebuild
  (see git history from the "Stage 0…6" commits).


## Spam scoring (`src/cleanup`)

Pipeline: `adapter.build_email_record` → `features.extract_features` →
`heuristics.score_heuristics` (rule signals) + `model.get_scorer().predict` →
`scoring.fuse_scores` (`heuristic*0.35 + ml*0.65`) → `classify_bucket`. Two callers:
`live_scan.classify_messages` (the live inbox pass) and the dead `runner.run_scan`.
`LiveScanCoordinator` (`src/ui/mail_scan.py`) drives the live pass: `classify_rows`
labels a page cheaply from the allow/block lists + the persisted `scan_cache.json`
(`(folder_raw, uid) → verdict`), then `scan()` fetches bodies for the still-`None` tail
in a capped `_SCAN_BURST` (80) and scores them off-thread. `scan()` skips
`(folder_raw, uid)`s already in `self._attempted` (recorded per session, cleared on
account switch) so a uid whose body fetch fails — absent from the result, so it never
gets cached — isn't re-fetched and re-scored on every poll (that was an inbox flicker);
a scroll (`scan_visible` → `scan(..., retry=True)`) still retries it. Only the **Inbox
and Junk** folders are scanned (`scannable_folders`, checked in `on_page` and
`scan_visible`) — spam scoring means nothing on Sent / Drafts / Trash, and fetching 80
bodies to score your own outgoing mail made those folders slow to open. `_apply` writes a
whole burst's verdicts with one `MessageListModel.update_messages` call — one re-group +
one repaint, not one per uid.

The model is a **learning Naive Bayes** (`bayes.NaiveBayes`, pure): seeded once from
`seed.SEED_SPAM` / `SEED_HAM` (Python string constants — no spec change), persisted to
`spam_bayes.json` (0600), retrained on every correction. `model.get_scorer()` is a
`threading.RLock`-guarded process singleton (`reset_scorer()` for tests — the conftest
autouse fixture calls it). `predict` maps the raw NB probability to `[0.12, 0.88]` so a
confident false positive lands in *review*, not *spam*. Tokens = words (subject doubled)
+ structural pseudo-tokens (`__spf_fail__`, `__url_mismatch__`, `__from_domain:<d>__`, …).

Feedback wiring: `MainWindow._learn_from_feedback(pairs, spam=)` fetches the bodies
off-thread, `scorer.learn(record, spam=)`, then re-scores **only those labelled
messages** in place (`live_scan.classify_record` on the record it already parsed) and
writes the new verdicts straight into `_scan_cache` + the list. It never clears the rest
of the folder's cache — a single correction used to force a full re-fetch of everything
in view, which made the list flicker. Called from `_mark_spam` (spam), `_not_spam`
(ham, ＋ `remove_spam`), `_report_phishing` (spam).

**Report phishing** — `report.py` (GUI-free): `report_targets` = APWG + `abuse@<domain>`
(RFC 2142, skips big mailbox hosts) + `BRAND_REPORTS` hit when a message names a brand
but isn't DKIM-aligned to it; `build_phishing_report` wraps the original as a
`message/rfc822` attachment. `ReadingPane.report_phishing_requested` +
`MainWindow._report_phishing`: always block + move to Junk + learn; forwards only when
`Settings.report_phishing_forwards` and after a confirm listing every recipient.
`bundle.py` MANIFEST carries `spam_bayes.json`.

## Recurring events, exceptions &amp; reminders

Local events live in `calendar.db`; synced Google events arrive pre-expanded and are
read-only. One CalDAV collection can be **two-way synced** with the local store (see
"Two-way calendar sync" below) — those events are `source="local"` and editable.
`src/calendar/recurrence.py` is pure (dateutil): `build_rrule(freq, *, interval, count, until, byday, bymonthday,
bysetpos)`, `parse_rrule`, `describe`, `expand`, `cap_until` (end a series before a
date), and `resolve_occurrences(master, overrides, start, end) -> [(occ_start, override|None)]`
— the exception-aware core.

**Exception model** (all local): the master carries `CalendarEvent.exdates: list[str]`
(deleted occurrence datetimes); an **override row** is a normal event with
`recurrence_id` (the ISO slot it replaces) + `series_id = master.uid`, uid
`f"{master.uid}@{ts}"`, `recurrence_rule=None`. `calendar.db` gained `exdates`,
`recurrence_id`, `series_id` columns (ALTER-TABLE migrations in `store._ensure_schema`,
run once per process per DB path — `_connect` still hands out a fresh short-lived
connection per call, since these run on both the GUI thread and calsync workers);
`store.list_overrides()` / `delete_series()`. `model._expand_recurring` runs
`resolve_occurrences` with `store.list_overrides()` and emits the override (its own
start/end) or a generated copy (uid `base::<ts>`, `recurrence_id` = the slot).

**Invite replies** — `CalendarBridge.on_invite_response`: save the event, email the
organiser, then `_remove_invite_from_inbox(row, …)` moves the invitation email to Trash
via `_triage.move` (undo toast) when `Settings.remove_invite_after_response` (default on;
toggle on the Calendar settings page). COUNTER routes to `propose_new_time`.

**Edit/delete UX** — `CalendarPane._ask_recurrence_scope(deleting=)` (a 3-button dialog)
returns `this` | `following` | `all`; `_apply_scoped_save` / `_apply_scoped_delete`:
*this* writes/removes an override or adds an exdate; *following* `cap_until`s the master
and starts a fresh series at the occurrence (re-pointing later overrides/exdates);
*all* is the old whole-series behaviour. Dragging one occurrence (`_move_event`) is
always a single-occurrence override, no prompt. `EventEditor(scope=)` hides the Repeat
row for `"this"`; weekly shows weekday toggle buttons, monthly a "day N / Nth weekday /
last weekday" combo (`_current_rrule` / `_load_recurrence` via `parse_rrule`).

`CalendarEvent.reminders: list[int]` + a `calendar.db` `reminders` column.
`MainWindow._check_event_reminders` (shared 60 s timer) fires a tray notification once
per occurrence, deduped in `reminded.json` (pruned to 2 days).
`Settings.calendar_default_reminders`. **`Bravamail.spec` `collect_all('dateutil')`.**

## Meetings: free/busy, propose new time, video links

`src/calendar/freebusy.py` is pure except `google_freebusy(profile, emails, start, end)`
(Google freeBusy API, reuses `google_calendar._access_token`/`_request`):
`parse_freebusy_response`, `merge_busy`, `find_free_slot` carry the tests. `EventEditor`
has an attendees `AddressField`, an **Add video call ▾** menu built from
`Settings.meeting_link_templates` (`[{label,url}]`, edited on the Calendar settings
page), and a **Check times** / **Find a slot** pair — the editor emits
`freebusy_requested(emails, start, end)` and `CalendarPane._run_freebusy` runs the
lookup through `run_async` and calls `dlg.set_freebusy(...)`. Reading-pane invites gain
**Propose new time…** → `invite_response.emit(row, event, "COUNTER")` →
`MainWindow._propose_new_time` opens a prefilled `EventEditor`, then
`ics.build_reply_ics(..., "COUNTER")` (`METHOD:COUNTER`, `DTEND`, `PARTSTAT=TENTATIVE`)
is emailed to the organiser via `_email_invite_reply`.

**Join video call** — `src/calendar/meeting_url.py` (pure): `find_meeting_url(location,
description)` / `event_meeting_url(event)` match a Zoom/Meet/Teams/Webex/Whereby/Jitsi/
Chime URL. `CalendarPane._show_event_menu` adds "Join video call"; `_event_row` shows a
**Join** button when `_is_joinable_now(ev)` (10 min before start → end). `_open_url` is
the shared opener.

**Per-event time zone + travel time** — `CalendarEvent.time_zone` (IANA, `""` = this
Mac) and `travel_minutes`, both local-only, both `calendar.db` columns with ALTER-TABLE
migrations in `store._connect` + `store._COLUMNS` / `_row_to_event` / `save_event`, both
carried through recurrence expansion (`model._expand_recurring` uses `replace()`).
`event_editor.py`: `_LOCAL_TZ`, `_zone_for(name)`, `_qdt(dt, zone)` / `_from_widget(qdt,
zone)` do all naive↔aware conversion — **this replaced a latent bug where the widgets
reinterpreted their local wall clock as UTC on save, shifting every edited event by the
UTC offset on non-UTC Macs.** A "Time zone" combo (`_COMMON_ZONES` + editable) sets
`self._time_zone` via `_on_zone_changed`, with a live `_tz_hint`. Travel time: a
`_travel_box` combo; `week_layout.Placed.travel_height` draws a hatched band above the
event (`week_view._paint_event`, `QBrush(..., BDiagPattern)`); `_event_row` appends
"leave N min early"; `MainWindow._check_event_reminders` fires a one-shot
"Time to leave" `_plain_notify` `travel_minutes` before the start.

**New Event from Message** — `MainWindow._event_from_message(row, focus_date)` (via the
list context menu "New Event from Message…" or dragging a message onto `CalendarPane`,
which `setAcceptDrops` + `dropEvent` → `email_dropped(date|None)`): subject → title,
sender → attendee, a From/date/snippet note. `CalendarPane.create_prefilled` gained
`description` / `attendees` params.

## Two-way calendar sync (`src/calendar/calsync.py`)

Opt-in. `Settings.calendar_sync_target` = `"<caldav account>\t<calendar url>"` (`""` = off;
migrated from the old `calendar_publish_target`), edited on the Calendar settings page
(**Calendar sync (two-way)** group; **Sync now** = `_CalendarPage._publish_all` →
`calsync.sync_once`).

`calsync.py` (GUI-free): a **pure `plan(local, remote, tombstone_uids, *, now)`** returns
`Op`s (`pull` / `push_create` / `push_update` / `push_delete` / `local_delete` /
`clear_tombstone`); `sync_once(target)` does the CalDAV I/O and applies them, never raising
(problems land on `Outcome.errors`). A **series** = master + its per-occurrence override
rows, one CalDAV object per RFC 4791, keyed by the master UID; `index_local`/`index_remote`
build the `LocalSeries`/`RemoteSeries` maps.

Conflict rule: `sync_etag != remote etag` ⇒ server changed; `sync_dirty` ⇒ local changed;
both ⇒ **most-recent-wins** by `updated_at` vs the ICS `LAST-MODIFIED` (`Outcome.conflicts`
counts them, `sync_state` reports).

New `CalendarEvent` fields + `calendar.db` columns (ALTER-TABLE): `sync_url`, `sync_etag`,
`sync_dirty`, `updated_at`. New `sync_tombstones` table (`store.delete_event`/`delete_series`
auto-record one for any synced row — inert when sync is off). `store` helpers:
`list_by_calendar`, `adopt_local` (re-home `calendar_id="local"` rows on first enable),
`reassign_calendar` (on target change), `add/list/clear_tombstone`.

`ics.build_calendar_ics(master, overrides)` emits RRULE / EXDATE / VALARM / RECURRENCE-ID /
LAST-MODIFIED(from `updated_at`); `parse_events` reads them all back (+ STATUS).
`caldav_client.upsert_event` unused by calsync (it uses raw `save_event`/`event_by_url`).

`CalendarModel`: `set_sync_target(raw) -> changed?`; `save`/`delete` mark the row dirty,
re-home its `calendar_id` onto the target, then `_push_soon()` (`run_async(sync_once)`);
`_fetch_external`'s `work()` runs `sync_once` first and **skips the target calendar** in the
read-only CalDAV pass; `done()` `_reload_local()`s to pick up pulls. `MainWindow._on_poll_tick`
calls `calendar.model.refresh_external()` while the calendar is live.

## Quick-add &amp; ICS subscriptions

`src/calendar/quick_add.py::parse(text, now)` is a pure regex parser →
`QuickEvent{title,start,end,all_day,location}` (or `None` to fall back to the editor);
`CalendarPane._quick_add` field, Shift+Return opens the editor via `create_prefilled`.
`src/calendar/ics_subscriptions.py` — `IcsSubscriptionStore` equivalent
(`ics_subscriptions.json`, `[{id,name,url,color}]`) + `fetch_subscription(sub, start,
end)` (stdlib `urllib` + `ics.parse_events` + `recurrence.expand` — ICS feeds aren't
pre-expanded; `webcal://` → `https://`). `model._fetch_external` iterates them into
`self._external` with `source="ics"` (`SOURCE_COLORS["ics"]`). Edited on the Calendar
settings page (`_CalendarPage.collect` side-persists them — they're not a `Settings`
field). `bundle.py` MANIFEST carries `ics_subscriptions.json`.

**Sidebar checklist** — the Calendar view's sidebar body (`src/ui/sidebar.py`) is the
month navigator (`MiniMonth`) plus `_CalendarListBlock` underneath it, a checkable row
per calendar in play: **My Calendar** (local, always shown), one row **per Google
sub-calendar** — the same "Other calendars" (shared calendars, holidays, resources) you
see on calendar.google.com, not just the primary one — one row per CalDAV account (by
profile name), one row per `IcsSubscription`. Unchecking a row doesn't disconnect or
delete anything — it hides that calendar's events everywhere.
`CalendarModel.known_calendars() -> list[(key, label, colour)]` builds this: `"local"`,
`f"google:{calendar_id}"`, `f"caldav:{profile.name}"`, `f"ics:{sub.id}"` (colour `None`
for My Calendar falls back to the sidebar's own `theme.palette().muted_text` tint, not
a literal). `Sidebar.calendar_visibility_changed(set[str])` (unchecked keys) →
`MainWindow._on_calendar_visibility_changed` persists them to
`Settings.calendar_hidden_calendar_ids` (`dataclasses.replace` + `save_settings`, same
direct-mutate idiom as `_toggle_group_by_date` — not routed through the Settings dialog)
and calls `CalendarModel.set_hidden_calendars(keys)`, which filters `all_events()`
through `_hidden_key(event)` — the single choke point every view (week/day/month/year/
schedule, the mini-month's dots, reminders) already reads through, so hiding a calendar
there is enough.

**Learning names without an extra network round trip** — Google's own calendar names
and colours ride along for free: `_fetch_external`'s `work()` already calls
`google_calendar.list_calendars(google)` to get the ids worth fetching events for
(`selected` doesn't gate this — an unchecked-in-Google calendar is still listed and
still toggleable here), so it also captures `{id: {name, color, primary}}` into
`self._google_calendars` (`name` prefers `summaryOverride` over `summary`; the primary
calendar is always labelled "Google Calendar" rather than the account's own email
address). Until the first live fetch completes, `known_calendars()` shows a single
"Google Calendar" placeholder (key `"google"`, inert — no event ever carries that bare
key) so *something* renders immediately; `self.calendar.events_changed` is connected to
`MainWindow._refresh_calendar_list` so the sidebar upgrades to the real per-calendar
list the moment that fetch lands, without waiting for a view switch or a trip through
Settings. **CalDAV events are keyed by URL, not by account** — an account's calendar
URLs are similarly only learned during a live fetch (`caldav_client.list_calendars`,
which records `calendar_id -> profile.name` into `self._caldav_owner`), so hiding a
CalDAV account has no effect on its events until at least one fetch has completed after
startup; it self-corrects the same way. `MainWindow._refresh_calendar_list` also runs on
startup, on switching into the Calendar view, and after Settings closes (where
accounts/subscriptions are added, edited, or removed) — and, each time, pushes the same
hidden set into `OverviewPane.set_hidden_calendars` too: Overview keeps its own
independent `CalendarModel` (its own fetch window, feeding the agenda column's upcoming
events) rather than sharing `CalendarPane`'s, so without this a calendar hidden in the
sidebar checklist would keep showing up there.

**A rejected CalDAV login gets its own actionable button** — `CalendarModel.caldav_error
= Signal(bool)` mirrors `google_error`'s reasoning exactly: whether *any* configured
CalDAV account was rejected on login (`"Unauthorized"`/`"AuthorizationError"` in the
exception text) during the last fetch, structural rather than sniffed from the banner
string, so a CalDAV account that happens to be *named* "Google Calendar" in Settings
can't be mistaken for the real Google integration failing (and vice versa — that
mistake was itself a fixed bug; see `google_error`'s own comment). `CalendarPane` shows
a separate **Update CalDAV login…** button (opens Settings' **CalDAV** page) alongside
the existing **Reconnect Google…** one, each gated on its own signal — before this fix, a
rejected CalDAV login only ever produced plain, unactionable error text.

**Event colour matches its own calendar, not just its source** — `CalendarModel.
event_color(event) -> str | None` looks up `event`'s `_hidden_key` (the same key
`known_calendars()` uses) in a cached `key -> colour` map built from `known_calendars()`
itself (`self._color_map_cache`, invalidated on every `changed` emit via a `changed.
connect(self._invalidate_color_cache)` wired in `__init__` — cheap to rebuild, but
avoids re-reading CalDAV/ICS config from disk once per event during a render pass).
Returns `None` for local events (callers fall back to the theme's own accent, as
before) and for anything not in the current calendar list. `CalendarPane._event_color`
(the one function every view — week/day/month/year/schedule — already paints through)
and `OverviewPane._event_row` both call this instead of the old flat `SOURCE_COLORS.
get(event.source)`, so two differently-coloured Google sub-calendars, or two ICS
subscriptions, now actually paint differently instead of collapsing onto one colour per
source.

## Google Calendar: bundled OAuth client, PKCE, offline cache

**Sign-in** — `src/accounts/google_oauth.py` runs an installed-app **PKCE** flow
(`sign_in(client_id="", client_secret="")` → `(access_token, refresh_token, email)` —
mind the order). Empty client fields mean "use the bundled client": `resolve_client`
falls back to `load_bundled_client()`, which reads `packaging/google_client.json`
(git-ignored; `Bravamail.spec` adds it as `bravamail_google_client`; `$BRAVAMAIL_GOOGLE_CLIENT_JSON`
overrides; dev checkout falls back to the repo copy). A connection made with the bundled
client stores **empty** `oauth_client_id`/`oauth_client_secret` in
`google_calendar_account.json` so rotating the bundled secret in an app update is
transparent. `_GooglePage` shows a plain **Connect Google Calendar** button; the client
ID/secret fields live in a collapsed **"Use your own OAuth client (advanced)"** group.
`_GooglePage` also carries a step-by-step **setup blurb with links** (a rich-text
`QLabel`, `setOpenExternalLinks`) — the simple connect steps + the "hasn't verified this
app" note + links to review/revoke access; the Advanced group's hint links to the Google
Cloud Console pages (create project / enable Calendar API / consent screen / credentials).
Google events are shown **read-only** (see the recurrence section) — the blurb and the
in-app Help both say so. Keep this blurb and Help's "Connecting Google Calendar" topic
in step.

**Access-token cache** — `refresh_access_token(..., *, force=False)` caches
`refresh_token → (access_token, expiry)` in a module-level RLock'd dict, ~5 min skew,
in memory only. One `invalid_grant` evicts the entry. Covers Calendar, `freebusy`,
IMAP and SMTP (all call the same function). `clear_token_cache()` for tests (conftest
autouse) and on disconnect / re-sign-in.

**auth-expired signal** — `GoogleCalendarError.auth_expired` is set by `_access_token`
(wrapped `invalid_grant`) / `_request` (HTTP 401). `CalendarModel._google_error` keys
off it; `CalendarModel.auth_expired = Signal(str)` emits `"Google Calendar"` on failure
and `""` on a healthy Google pass. `CalendarPane` re-emits as `calendar_auth_expired`;
`MainWindow._on_calendar_auth_expired` fires one `_plain_notify` per source
(`_calendar_auth_notified`, cleared on the `""` recovery signal). The in-pane banner +
**Reconnect Google…** button already existed.

**Offline event cache** — `src/calendar/external_cache.py` (GUI-free) owns two tables in
`calendar.db` (`external_events`, `external_windows`; DDL in its own `_connect`, not
`store._connect`). `CalendarModel._fetch_external`: on a successful Google/CalDAV/ICS
fetch, `replace_window(source, calendar_id, start, end, events)` write-through; on
failure, `load_cached(start, end, sources=[...])` so the calendar never blanks. First
`_fetch_external` of a session also primes `self._external` from the cache synchronously
(`_external_primed`). `_maybe_backfill` (≤ every 6 h, off-thread) caches a wide band
(−90 d … +365 d) and `prune`s events older than 180 d. `external_cache.forget("google")`
on disconnect. `CalendarEvent`⇄JSON via `dataclasses.asdict` + ISO datetimes, tolerant
of schema drift. `app.py --self-test` asserts the bundled client loads when `sys.frozen`.

## Contacts (`src/contacts`)

GUI-free: `store.py` (sqlite `contacts.sqlite3`; `source` = local/harvested/carddav),
`carddav.py` (minimal PROPFIND/REPORT/PUT/DELETE over `urllib`, vCards via `vobject`),
`sync.py` (one-shot pull), `carddav_store.py` (`CardDavAccount` JSON, 0600).
`src/ui/contacts.py::ContactsBook` lazily opens a `ContactStore` and merges it ahead
of the harvested `contacts.json` for `suggest()` / `all_labels()`; `record()` also
`record_harvested()`s. UI: `contacts_window.ContactsWindow`, `settings_window._ContactsPage`.
`MainWindow._sync_carddav` (15-min throttle) runs on launch + poll + Settings-close.
**`Bravamail.spec` `collect_all('vobject')`.**

## Adding an account: provider quick setup

`src/accounts/providers.py` (pure): `ProviderPreset{key,label,imap_host,imap_port,
use_ssl,smtp_host,smtp_port,smtp_use_tls,help_text,help_url}` + `PROVIDERS` (Gmail,
Yahoo Mail, Outlook.com, iCloud Mail) and `preset(key)`. `_AccountsPage`
(`settings_window.py`) shows a **Quick setup** row of buttons above the manual form —
one per `PROVIDERS` entry plus **Other (IMAP)**. Picking a provider
(`_apply_provider`) fills in the IMAP/SMTP host, port and encryption (username /
password / display name untouched, and every field stays editable — a head start, not
a lock) and shows `help_text` + a `help_url` link (e.g. Gmail's App Passwords page) in
`_provider_hint`, a `QLabel` with **`LinksAccessibleByMouse` only** — not the fuller
`TextBrowserInteraction` other hint labels in this file use, which also makes the text
selectable and can read a click with any drag as a text-selection instead of a link
activation. **Other (IMAP)** (`_apply_other`) clears the host fields back to a blank
manual-entry state. The row is **disabled while editing an existing account**
(`_set_provider_row_enabled(False)` in `_load_into_form`, re-enabled by `_new()`) —
quick setup only ever applies to adding a new one. No POP3 — `AccountProfile` and the
whole session/cache/sync stack are IMAP-only; "Other (IMAP)" is deliberately not
"Other (IMAP/POP3)".

**"Sign in with Google" for mail** — Gmail's tile alone also shows a
`_google_signin_btn` (`_sign_in_with_google`): the same bundled-client PKCE flow
`_GooglePage`'s Calendar "Connect" button uses (`google_oauth.sign_in`), but passing
`scope=MAIL_SCOPES` (`"https://mail.google.com/ openid email"`, new in `google_oauth.py`
alongside the original calendar-scope default) instead of the calendar scope. A
successful sign-in stages `{"refresh_token": ...}` in `self._pending_google_oauth`
(nothing is saved yet), fills the username from the returned email, and disables the
password field ("Not needed — signed in with Google"); `_form_profile()` folds the
pending grant into the profile as `auth_type="google_oauth"` +
`oauth_refresh_token=...` (empty `oauth_client_id`/`secret` = the bundled client) only
at Save. Picking a different provider, **Other (IMAP)**, **New**, or loading a different
existing account into the form all clear it (`_clear_pending_google_oauth`) so a stale
grant can't attach to the wrong account. Loading an **existing** `auth_type=
"google_oauth"` account into the form shows the same disabled-password / "signed in via
Google" status, but not the sign-in button itself — re-authenticating an existing
account isn't wired up (only adding a new one is).

`https://mail.google.com/` is a Google **restricted** scope (full mail access) — much
stricter than the calendar scope, which only needs the click-through "unverified app"
warning. Production access needs a completed Google security assessment; until that's
done, sign-in only succeeds for the developer's own account and whoever is added as a
test user in the Google Cloud Console — everyone else gets an outright refusal from
Google, not just a warning to click past.

The **Aliases** `QPlainTextEdit` is the one multi-line field on the Accounts form;
`setTabChangesFocus(True)` makes Tab move to the next field (SMTP host) like every other
field here, instead of Qt's default for a multi-line editor (insert a literal tab
character).

## Identities / send-as aliases

`AccountProfile.aliases: list[str]` + `display_name` (in `accounts.json`, edited on the
Accounts settings page). `AccountProfile.identities()` = `[username, *aliases]` deduped;
`from_header(addr)` formats `"Display Name <addr>"`. Everywhere "my address" was a single
string it's now the identity list: `inbox_views.addressed_to_me` / `classify_list_view`
take `str | Iterable[str]`; `MessageListPane.set_my_addresses`; `_allowlist()`;
`receipts.own_addresses_from` reads `.aliases`. Compose shows a **From** `QComboBox` only
when `len(identities) > 1` (`ComposeWindow._chosen_from` / `_chosen_address`);
`open_reply` / `open_forward` pass `from_address=_identity_for_reply(profile, original)`
(the account address the original was sent to). `reply_all_recipients` (`src/send/
compose.py`) accepts the identity set so Reply All never re-adds one of your own
aliases to **cc** — but the identity set never excludes the **sender** from **to**, even
when the sender happens to equal one of your own addresses (a note to yourself, or an
automated message whose `From` is your own address): Reply always targets whoever the
message came from. Filtering `to` by "is this me" used to silently empty it in exactly
that case — a real bug, not intentional; see `test_reply_keeps_the_sender_even_when_it_
is_one_of_your_own_addresses` in `tests/test_compose.py`.

## Compose: address chips &amp; spell-check

`src/ui/address_field.py::AddressField` replaces the To/Cc/Bcc `QLineEdit` — a
`QLineEdit`-compatible surface (`text`/`setText`/`setFocus`/`setEnabled`) so
`compose_window` is otherwise unchanged; chips carry a known-contact / new / external
dot. `src/ui/spellcheck.py::SpellHighlighter` (a `QSyntaxHighlighter`, `pyspellchecker`
backend, lazy dict, `user_words.txt`) underlines the compose body; the body's
custom context menu adds suggestions + add-to-dictionary + Rephrase-with-AI.
`Settings.spellcheck_enabled`. **`Bravamail.spec` must `collect_all('spellchecker')`** —
its word-frequency dictionaries are data files PyInstaller misses otherwise.

**Missing subject/body confirmation** — `ComposeWindow._confirm_send_if_missing_subject_
or_body()` (a `QMessageBox.question`, default **No**) fires from `_send()` (after the AI
Coach gate, so it also covers "Send anyway" past the coach) and from `_schedule_send()`
(Send later). A warning, not a hard block, like the "at least one To address" check in
`_build_message` — an intentionally bare subject or body is a real use case (a one-line
reply, a subject-only heads-up). Drafts never hit this (`_build_message(for_draft=True)`
is a separate path with no confirmation). **Every "nothing useful for the coach to do"
branch of `_coach(then_send=True)` must fall through to `_send()`, never dead-end** — an
AI failure already did this (`_coach`'s `failed()`: "don't strand the user -- let the
send through"); an **empty body** used to bail with just a "Nothing to check yet." status
and never call back into `_send()`, which with Coach-on-send enabled made a subject-only
message *impossible* to send at all (no coach panel, no confirmation dialog, nothing) --
now that branch sets `_coach_cleared = True` and calls `_send()` too, same as the
AI-failure branch, so the empty-body case reaches the confirmation above like everything
else.

## Reading pane HTML rendering (`src/ui/mail_html.py`)

`render_mail(message, *, load_remote=, remote_bytes=)` turns a message into HTML safe
for **`QTextBrowser`** — `QTextDocument`'s own limited HTML/CSS-subset renderer, not a
web engine (`QTextBrowser` executes nothing: no JS, no network unless we let it — the
whole point). Comments (`_COMMENT_RE`) / `<script>` / `on*=` handlers / meta-refresh are
stripped; `<img>` src is routed to `cid:` inline parts, a blocked-remote placeholder
(the 1×1 `_BLANK_PIXEL`), or a fetched remote image, via `_fix_img`.
`has_fixed_layout_table` + `LineWrapMode.NoWrap` keep a table-based template (invoices,
marketing mail) at its natural width with a horizontal scrollbar instead of QTextDocument
crushing rigid columns down to one character per line trying to reflow them.
`scale_font_sizes` rewrites hard-coded tiny px/pt sizes since `zoomIn()` only scales
unstyled text.

**A percentage-sized `<img>` with no numeric `width=` fallback gets mis-sized** —
reproduced end to end against a real marketing email (a HeyGen newsletter) and fixed:
an `<img style="width:100%; height:auto;">` with no `width=` HTML attribute, nested
several `<table>`s deep inside a fixed-width (`620px`) ancestor, rendered at roughly its
full *intrinsic* pixel size (ignoring the percentage) — large enough to visually overlap
the very next block (a heading, in the real case) instead of sitting cleanly above it.
Every *other* image in the same template that already carried a `width=` attribute
rendered fine. `_size_it(tag, data)` fixes this for any `<img>` lacking a `width=`
attribute (`_WIDTH_ATTR_RE` gate — an image that already has one is left completely
untouched) by decoding the real image via `QImage.fromData(data)` and injecting its true
pixel `width=`/`height=`. Getting this to actually stick needed two things, both
confirmed necessary by bisecting the live repro render (`grab()`ing the `QTextBrowser`
to a `QPixmap` and inspecting it) down to individual CSS declarations:
1. **Strip any `width`/`height`/`max-width`/`max-height` left in `style="..."`**
   (`_STYLE_ATTR_RE` + `_CSS_SIZE_PROP_RE`, scoped to just that attribute's own value so
   it can't reach past a quote into a neighbour) — CSS always overrides a presentational
   HTML attribute, so `width:100%` left in place made the injected `width="500"`
   silently do nothing.
2. **Strip any *existing* `width=`/`height=` HTML attribute too, not just add a new
   one alongside it** (`_HTML_SIZE_ATTR_RE`) — the real template had a stray trailing
   `height="auto"` with no accompanying `width=` (so the "already has a `width=`" gate
   still let it through), and Qt resolved the resulting *duplicate* `height=` in favour
   of the "auto" copy, silently undoing the pixel one.
Harmless when the percentage sizing would have been correct anyway: `has_fixed_layout_table`
already means the browser ignores CSS width/height there, so an oversized image just
gets a horizontal scrollbar instead of silently overlapping the next block. When
debugging a QTextDocument layout artifact like this again, don't trust `blockBoundingRect`
geometry alone (it can look non-overlapping while the actual paint isn't) — render to a
`QPixmap` via `.grab()` on an offscreen `QTextBrowser` and look at it.

**Remembering "Load images" per message** — `src/ui/remote_images.py::RemoteImagesStore`
(`remote_images.json`, `{"allowed": [[account, message_id], ...]}`, mirrors
`src.ui.pins.PinStore`) remembers that a message's remote images were explicitly
approved, so reopening the *same* message later doesn't ask again — clicking "Load
images" is a one-time decision per message, not per render. `MainWindow._remote_images`;
`_load_remote_images_into` (both the docked pane and a popped-out `MessageWindow` route
through it) records the approval via `pane.current_row()` / `pane.current_message()`
(`Message-ID`, normalised the same way `PinStore` normalises one) the moment "Load
images" is clicked — before the fetch even completes. `MessageOpener._remote_preapproved
(row, message)` checks it on every open and passes `remote_preapproved=True` into
`ReadingPane.show_message`/`MessageWindow.show_message`, which treats that exactly like
the existing `_auto_load_images` (the global "don't block remote images" setting) for
*this* render: the gate is skipped and `load_images_requested` fires immediately to
actually fetch them (approval is remembered, not the image bytes themselves — those
still refetch each time, same as the global auto-load path always has). A different
message, even from the same sender, is unaffected — only its own Message-ID is checked.

**Opening an attachment** — `ReadingPane._build_attachments` (per-row **Open** +
**Save…** buttons) had no view path at all until it was reported that attachments
"can't be viewed": **Save…** wrote to a chosen path but nothing ever offered to open
one, and neither button reported a write failure (`Path.write_bytes` raising straight
out of a Qt slot — silent from the user's side). `_open_one(name, payload)` writes the
attachment into a **fresh `tempfile.mkdtemp()`** (never a shared/reused temp dir — two
attachments named the same from two different messages must not collide or overwrite
each other) and hands it to `QDesktopServices.openUrl`, which launches whatever app
macOS has associated with that file type; a `False` return (nothing registered) and any
`OSError` from either `_open_one` or `_save_one`/`_save_all` now surface as a
`QMessageBox.warning` (`_save_all` collects every per-file failure into one dialog
rather than stopping at the first). No in-app preview — this only ever hands off to the
OS, same as double-clicking the file in Finder would.

## Signatures &amp; Templates

`src/ui/signatures.py` — `SignatureStore` over `signatures.json`; multiple, optionally
per-account, `on_new` / `on_reply` scoped; `for_context(account, replying=)` resolves
which to pre-fill. `Signature` carries `text` **and** `html` (`is_rich` when `html` is
set — bold/links/images, images inline as `data:` URIs). Compose inserts it after the
`-- ` `DELIMITER` via a `QTextCursor` (`_append_signature` / `_set_signature`, the
format-bar `QComboBox` swaps by finding the delimiter block and replacing to end so the
body above keeps its formatting); `_build_message._embed_data_images` rewrites the
signature's `data:` images to `cid:` inline attachments at send. Both the manager editor
and the compose body are `src/ui/rich_text.py::RichTextEdit` (resolves `data:` image
URIs; `image_data_uri` / `body_html` / `data_uri_images` helpers). Legacy
`Settings.compose_signature` migrates into a "Default" signature on first run. `src/ui/templates.py` — `TemplateStore`
over `templates.json` + pure `placeholders()` / `fill()` for `{{token}}` prompts.
`MainWindow` owns both stores and threads them into the compose factories as
`sig_store` / `tmpl_store`; it reloads them after Settings closes. Manager UI:
`settings_window._SignatureManager`; templates are managed from the compose menu.

## Export / import settings

`src/settings/bundle.py` (GUI-free) — a `.zip` of selected config files + a
`manifest.json` marker (`BUNDLE_MARKER = "bravamail-settings"`). `MANIFEST` lists each
`BundleItem{filename,label,group,default,strip_rule_state}`; the `GROUP_SENSITIVE`
group (accounts, `pgp_secret.asc`) is opt-in. `export_bundle` strips `mail_rules.json`'s
machine-local `_state`; regenerable caches (`mail_cache` / `search_index`) are never
included. `import_bundle` validates the marker, backs up each replaced file to
`<name>.bak`, writes atomically; needs an app restart to take effect. `src/ui/
settings_bundle_dialog.py::SettingsBundleDialog(mode=)` is the grouped checklist;
**File → Export Settings… / Import Settings…** (`MainWindow._settings_bundle`).

**Export a conversation** — `src/export/thread_export.py` (pure, self-contained —
imports only `ArchivedMessage` from `mail_archive`): `thread_to_mbox` (mboxrd),
`thread_to_eml_files` (one `.eml` per message, `<stem>.eml` when single),
`thread_to_html` (printable doc, prefers the HTML body, strips script/style),
`thread_slug`. List context-menu "Export Conversation…" → `MainWindow._export_conversation`
(fetches raw off-thread via `session.iter_raw_messages`) → `_write_conversation`; PDF
goes through `_html_to_pdf` (`QTextDocument` + `QPrinter.PdfFormat`, main thread).

**Unsubscribe & purge** — `ReadingPane`'s Unsubscribe button is now a menu:
`unsubscribe_requested` (plain) or `unsubscribe_purge_requested` →
`MainWindow._on_unsubscribe_purge`: runs the normal unsubscribe, `_sender_rules.add_spam`,
then `search_folder(from:addr)` every folder except Trash and `move_messages` the hits to
Trash (confirmed first; status message, no undo — Trash is the safety net).

## Local search index (`src/cache`)

`search_query.py` (`parse_query` / `build_match`, pure) turns the box string into an
FTS5 MATCH expr + metadata filters (`from:` `to:` `subject:` `has:attachment`
`before:` `after:` `"phrase"` `-word` `OR`). `search_index.py::SearchIndex` is a
GUI-free FTS5 store (`search_index.sqlite3`, `unicode61 remove_diacritics 2`,
`bm25()` rank), degrading to a no-op if the sqlite build has no FTS5 (`.enabled`).
`MainWindow._index`: `index_summaries(account, rows)` after every `_cache.save_page`
(subject/sender/snippet, `has_body=0`); `_index_opened_message` → `index_body` upgrades
a row with `extract_body_text` when a message is opened (`has_body=1`, never
downgraded). Search box gains an **Indexed** scope; `_run_local_search` also fires
automatically when `self._session is None` (offline). `IndexHit` → `MessageSummary`
via `_index_hit_to_row`. `tests/conftest.py` `_isolate_config_dir` (autouse) keeps the
index — and every other default-dir store — out of the real app-support folder.

**Favourites reordering** — `sidebar._FavouritesBlock._list` is
`QAbstractItemView.DragDropMode.InternalMove` (drag a row to reposition it, the standard
Qt in-place reorder — no custom drag logic); its model's `rowsMoved` signal drives
`_on_rows_moved`, which reads the list's new item order back into
`FavoritesStore.set_full_order(pairs)` — a **whole-order replace**, since a drag can
freely move a favourite past ones from *other* accounts, unlike `set_order(account, ...)`
(reorders one account's favourites among their own slots only) or `move(account, raw,
delta)` (single-step swap, backing the right-click **Move Up**/**Move Down** menu items,
which still work alongside dragging). `set_full_order` only accepts a genuine
reordering of the existing pairs — a mismatched set (something added or dropped) is
ignored rather than risk corrupting membership.

**Smart Folders** — `src/ui/smart_folders.py` `SmartFolderStore` (`smart_folders.json`,
global, `[{id,name,query}]`, mirrors `favorites.py`). `sidebar._SmartFoldersBlock` sits
between Favourites and the account blocks; `Sidebar.smart_folder_selected(id)` →
`MainWindow._open_smart_folder` fills the search box, forces the **Indexed** scope and
runs `_run_local_search(query)`. `_smart_folder_dialog(id | None)` is the new/edit form
(name + query + a debounced live `_index.search` count); `File → New Smart Folder…`.
`bundle.py` MANIFEST carries `smart_folders.json`.

**Attachments browser** — `src/ui/attachments_window.py::AttachmentsWindow` (toolbar
paperclip / `File → Attachments…`): a table of every indexed message with
`has_attachment=1` (a `parse_query(filter)` with `has_attachment=True` forced through
`_index.search`, newest-first), `message_selected` → `_open_overview_message`. No IMAP
work — index-only, offline.

**`SearchIndex.get_rows(keys)`** hydrates `(account, folder_raw, uid)` tuples back into
`IndexHit`s (for semantic-search results); **`address_activity(addr)`** returns
`{inbound, outbound}` message lists for the relationship panel.

## On-device semantic search (`src/ai/embed.py`, `src/cache/embed_index.py`)

Backlog #25/#26. A bundled model2vec static model (`potion-base-8M`, ~31 MB in
`src/ai/_embedding_model/`, git-ignored, fetched by `packaging/fetch_embedding_model.py`)
embeds message text on the Mac — no cloud, no AI key. `embed.py`: lazy, RLock'd,
`available()` / `embed_one` / `embed_many` (L2-normalised float32; `None` when numpy /
model2vec can't import). `embed_index.py::EmbedIndex` — one sqlite vector store
(`embed_index.sqlite3`), `upsert_many` / `similar(vec, k, exclude, accounts)` (cosine via
one numpy matmul) / `vector_for` / `missing`; `.enabled` is False without numpy.

`MainWindow`: `_embed_index`; `_index_opened_message` embeds the full body off-thread
(`_embed_texts`, `force=True`); `_embed_backlog` (poll tick) embeds ≤24 on-screen rows
from subject+snippet. Search scope **"Meaning"** → `_run_semantic_search`; reading-pane
**Similar** button (`find_similar_requested` → `_find_similar`, gated on
`embed.available()` via `reading.set_similar_enabled`); both go through
`_show_vector_hits` (hydrate via `_index.get_rows`).

**#26 replies** — `src/ui/reply_memory.py::ReplyMemory` (`reply_memory.sqlite3`): on send
of a reply, store `embed_one(incoming) + reply_text`; on a new reply, `suggest(incoming)`
returns the nearest stored replies. `MainWindow._wire_reply_memory` (both reply paths);
compose **Past replies ▾** (`set_reply_suggestions` / `draft_body` / `_insert_suggestion`).

**deps: `numpy`, `model2vec` (pulls `tokenizers`, `safetensors`, `jinja2`, `joblib`).**
None publish universal2 wheels — `build_app.sh` `delocate-merge`s numpy/tokenizers/
safetensors from per-arch wheels; `Bravamail.spec` `collect_all('model2vec','tokenizers',
'safetensors')` + `datas` for `bravamail_embedding_model` + `hiddenimports=['numpy']`;
`--self-test` imports them.

## Commitments, relationship panel, "why is this here?"

**Commitments (#27)** — `src/ui/commitments.py`: pure `find_commitments(body, sent_at)`
(first-person promise regex, quoted-text stripped) + `parse_due(sentence, now)`;
`CommitmentStore` over `commitments.json` (in `bundle.py` MANIFEST). `MainWindow._show_compose`
→ `_capture_commitments` on every send; `_check_commitment_reminders` (60 s timer, one-shot
`_plain_notify`); `_commitments_dialog` (`File → Commitments…`).

**Relationship panel (#28)** — `src/ui/relationship.py` pure `relationship_summary(addr, *,
inbound, outbound, events, now)` (counts, median reply gap, "waiting on you since",
attachments, shared events) + `humanize_delta`/`humanize_since`. `MainWindow._show_relationship`
(list context menu "About this sender…") feeds it `_index.address_activity` +
`calendar.model.all_events()`.

**"Why is this here?" (#29)** — `src/ui/placement.py` pure `explain_placement(row, *,
my_addresses, sender_overrides, matched_rules, thread_muted, snoozed_wake, folder_is_inbox,
focused_on) -> Placement | None` (muted &gt; snooze-wake &gt; rule &gt; sender override &gt;
spam verdict &gt; focused-inbox bucket). `ReadingPane._build_placement_strip` (ⓘ line +
Ghost fix button, `placement_fix_requested`); `MainWindow._explain_placement` (passed into
`reading.show_message(..., placement=)`) + `_on_placement_fix` routes to the existing
action (`_not_spam` / `set_view` / `_open_rules` / `_toggle_mute`).

## Quick Steps

`src/rules/executor.py` (`plan_ops`) is the pure action→ops planner shared by the rule
runner and Quick Steps; `MainWindow._carry_out_ops` applies a plan against a session.
`rules/models.QuickStep{name,actions,shortcut,id}` + `store.load/save_quick_steps`
(`quick_steps.json`, keyed by account). `MainWindow._quick_steps` reloads on account
switch; `_install_quick_step_shortcuts` binds each step's `QKeySequence`; the toolbar
**Quick Steps ▾** button and the list context-menu list them; `_run_quick_step` plans
+ applies to `message_list.selected_entries()` with an undo toast for the move.
`QuickStepsWindow` (File → Quick Steps…) edits them, reusing `rules_window._ActionRow`.
`RulesWindow.quick_step_requested` ("Make this a Quick Step") → `_make_quick_step_from_rule`.

**Sample Quick Step** — `store._sample_quick_step()` returns a "Read & Archive"
(mark read + archive) step needing no folder choice, so it's identical for every
account. `load_quick_steps` seeds it **exactly once ever per account**, tracked by a
dedicated `"_seeded"` list in `quick_steps.json` (`{"_seeded": [account, ...], account:
[...], ...}`) — not by whether the account's key is merely absent. An account can
already have `{"Work": []}` on disk from years of ordinary use (opening Quick Steps and
closing it with none defined) from long before this feature existed, and treating a
present-but-empty key as "already decided, nothing to seed" would make the sample
invisible for every real pre-existing account, not just new ones — the actual bug this
replaced. The rule now is: the first time (and only the first time) an account is ever
asked for, seed the sample **only if its list is currently empty**; either way, record
it in `_seeded` so that decision is never revisited (a user who intentionally deletes
the sample afterward keeps it gone). This is the same seed-once idiom the spam Bayes
model uses for its starter corpus, but keyed on its own marker instead of key-presence.

## Encryption (`src/crypto`)

GUI-free. `pgp.py` (PGP/MIME via **`pgpy`**) and `smime.py` (S/MIME via
**`cryptography`** `pkcs7`) each expose `sign` / `encrypt` / `verify` / `decrypt` plus
`is_signed` / `is_encrypted`. `cryptography` has no PKCS#7 signature *verification*, so
`smime.verify` reports the signer cert + validity window only — worded honestly in the
banner. `keyring.py` holds your own material — PGP secret as `pgp_secret.asc` (0600),
S/MIME `.p12` + passphrase in the macOS Keychain (service `Bravamail Encryption`) — and the
collected peer keys in `known_keys.json` (`KnownKey{email,kind,fingerprint,material,
source,seen_at}`). `wkd.py` is Web Key Directory lookup (z-base-32 SHA-1 of the
localpart). `message.py` is the orchestrator: `protect(msg, sign=, encrypt=,
recipient_emails=)` picks PGP if every recipient has a PGP key else S/MIME;
`unprotect(msg, sender_email=)` decrypts + verifies for the reading pane;
`harvest_keys(msg)` records `application/pgp-keys` parts and S/MIME signer certs.

Compose: **Sign** / **Encrypt** toggles (shown only when `keyring.has_pgp()` or
`has_smime()`); `_build_message` calls `_apply_crypto` last, on non-drafts only, with a
session-cached `ComposeWindow._pgp_passphrase`. Reading pane: `_decrypt_and_verify` runs
in `_rebuild`, renders `_crypto_banner`. Settings: `_EncryptionPage` (in `_pref_pages`,
has `collect()` for `crypto_sign_outgoing` / `crypto_encrypt_when_possible`).
**deps: `cryptography>=42`, `PGPy>=0.6`, `standard-imghdr` (py3.13 — pgpy imports the
removed stdlib `imghdr`); `Bravamail.spec` `collect_all('pgpy','cryptography')` +
`hiddenimports=['imghdr']`.** pgpy emits `CryptographyDeprecationWarning` noise from its
own internals — filtered in `pyproject.toml [tool.pytest.ini_options]`.

## @mentions, voting buttons, read receipts

All three are pure modules the compose window and reading pane consume:
- `src/ui/mentions.py` — `find_mentions(text, contacts)` resolves `@Name` against
  `ContactsBook.suggest` (longest run first, one unambiguous hit); `bold_mentions_html`.
  `ComposeWindow._build_message` adds resolved mentions to `to` and bolds them in the
  HTML part.
- `src/ui/voting.py` — `X-Bravamail-Vote: A|B` header + a plain prompt line, `PRESETS`,
  `encode_options` / `parse_options` / `options_of` / `response_in` / `tally`. Compose
  **Vote ▾** button sets `self._vote_options`; `ReadingPane._build_vote_card` renders
  buttons and a thread tally, emits `vote_cast(ask_message, option)` →
  `MainWindow._on_vote_cast` sends a one-line reply carrying `X-Bravamail-Vote-Response`.
- `src/ui/receipts.py` — `wants_receipt` (reads `Disposition-Notification-To`),
  `is_own_message`, `build_mdn` (RFC 8098 `multipart/report`). Compose **Receipt**
  toggle / `Settings.request_read_receipts` adds the request header (never on drafts).
  `MainWindow._maybe_offer_read_receipt` (called from `_show_message` /
  `_show_conversation`, deduped in `self._receipts_handled`) honours
  `Settings.send_read_receipts` = `ask` | `always` | `never`.

## Schedule Send

`src/ui/outbox.py` — a directory-backed queue (`outbox/<id>.eml` + `<id>.json`) for
"Send later". The compose window's **Send later ▾** button emits
`schedule_send_requested(EmailMessage, datetime)`; `MainWindow._schedule_send` queues
the raw message and mirrors it to the account's Drafts folder.
`MainWindow._process_outbox` (60 s timer + startup + each poll) sends due messages via
`send_message`, deletes the Drafts copy, and drops the entry; after ~10 failed tries it
gives up and leaves the Drafts copy. `File → Scheduled Messages…` manages the queue.
`send_later_presets()` in `outbox.py` is pure.

## Pin &amp; Snooze

Both are local, per-account, keyed by **Message-ID** (`pins.json`, `snooze.json`;
stores mirror `favorites.py`). **Pin** — `PinStore` + `MessageListModel.set_pinned`
floats those entries to the top and `InboxFilterProxy` always accepts them; the
delegate paints a pin glyph + an accent divider under the group. **Snooze** — moves
the message to a server `"Snoozed"` folder (`SearchSession.ensure_folder`, created on
first use) and records a wake time; `MainWindow._check_snooze_wakes` (60 s timer +
startup + each poll) uses `SearchSession.uid_of_message` to move due messages back to
the Inbox (fresh UID ⇒ top) and clears `\Seen`. `snooze_presets()` in
`src/ui/snoozed.py` is pure.

## Follow-ups &amp; mute

Both local, per-account, keyed by **thread key** (`src/search/threading.thread_key_of`).
**Follow up** — `FollowUpStore` (`followups.json`, mirrors `SnoozeStore`) + pure
`followup_presets`. Set from the list context menu ("Follow up ▾") or the compose
**Follow up** toggle (`ComposeWindow.followup_requested` → `_followup_from_sent`).
`MainWindow._check_followups` (shared 60 s timer + poll + startup) drops an item silently
when `_thread_has_reply_since` finds an inbound reply in the local Inbox cache after
`created_at`, else fires one notification (via `_plain_notify`) and removes it
(one-shot). `File → Follow-ups…` manages the queue. **Mute** — `MuteStore` (`muted.json`,
mirrors `PinStore`). `_on_page` filters muted threads out of the Inbox page on sight and
`_archive_muted` moves them to the archive folder; `_toggle_mute` mutes + archives the
selection. `bundle.py` MANIFEST carries both files.

## Tasks (`src/ui/tasks.py`)

Local, single-Mac to-do list. `TaskStore` over **`tasks.sqlite3`** (one `tasks` table;
columns are `[f.name for f in fields(Task)]` so the schema tracks the dataclass). Every
mutation (`add` / `update` / `remove` / `set_status`) writes through immediately with a
`commit()`; `save()` re-upserts the whole list as a belt-and-braces the UI still calls.
Failures are logged, not silently swallowed; a missing/locked DB drops to in-memory
only. A legacy `tasks.json` is imported once on first run (`_maybe_import_json` —
migrates a `done` bool → `status`, then renames the file `tasks.json.imported`). `Task`
carries `status` (one of `STATUSES` = `todo/doing/done`, labels in `STATUS_LABELS` =
To Do / In Progress / Completed — `Task.done` is a property `status == "done"`),
`priority` (`PRIORITIES` = `urgent/high/normal/low`), a `category` (a name from the
**shared global colour-category set** — the same `CategoryStore(shared=True)` mail uses,
passed into `TaskStore(categories=…)`; `TaskStore.category_color` / `defined_categories`
/ `category_store` front it, `formatting.label_color` is only the fallback hue for a
name not in the set), `remind_before` (minutes before `due` to fire, presets in
`REMINDER_LEADS`), and an optional message back-link.
`Task.__post_init__` normalises status/priority/category/remind_before;
`TaskStore.update` re-runs it and maps a legacy `done=` kwarg onto `status`.
`all(filter_=, category=, sort=, desc=)` accepts `open` / `todo` / `doing` / `done` /
`all` and `sort` in `smart` (the default: status_rank {doing:0,todo:1,done:2} → no-due
→ due → priority → created) / `due` / `priority` / `status` / `title` / `category` /
`created`.
Tasks is the **third sidebar view** next to Mail and Calendar: `Sidebar._segmented` is
`["Mail", "Calendar", "Tasks"]`, `view_mode_changed` emits `"mail"|"calendar"|"tasks"`,
`MainWindow._center_stack` carries `self.tasks_view` (`TasksView` in
`src/ui/tasks_window.py`), and the sidebar `_body` swaps to `_TaskFilterBlock`
(Open / To Do / In Progress / Completed / All + the global colour-category set as a list
with colour dots) driving `Sidebar.task_filter_changed → TasksView.set_filter`.
`MainWindow._refresh_task_categories` feeds the rail from `_categories.categories()`;
`startup_view` can be `"tasks"`.
`File → Tasks…` still opens the standalone `TasksWindow` dialog (wraps a `TasksView`,
adds its own status + Category dropdowns) — both ways coexist. The list is table-shaped:
`_HeaderRow` (a `chrome`-filled bordered strip of bold uppercase clickable column labels
→ sort, ▲/▼ on the active one) + `_TaskRow`s with aligned Status / Task / Category /
Priority / Due cells (widths in `_W`), faint zebra on odd rows. Above the header, `TasksView` has **Group by** (category / priority / status →
colour-keyed `_group_header` bands -- priority groups carry the priority colour,
category groups the category colour), a **Sort** combo, and a **Categories…** button
(`_open_category_manager` → the shared `CategoryManagerDialog`). `_TaskRow`: a status
combo, a click-to-cycle priority button, a **category `QComboBox`** (swatch + name from
the global set, or "—" for none; `_fill_category_combo`), and thin-bordered in-place
`QLineEdit`s for **title / due** (`_field_qss(p)`; commit on `editingFinished` /
`currentIndexChanged`, restyle in place, no re-sort). The due field (both the in-row one
and the add-row's `_new_due`) carries a trailing calendar-icon `QAction`
(`_add_calendar_picker`) — click it for a small popup `QCalendarWidget` instead of typing
`YYYY-MM-DD`; picking a date fills the field and fires `editingFinished` itself, so it
commits exactly like a typed edit, and keeps any time-of-day already in the field. Status/priority changes emit `resort` — the view rebuilds
via `QTimer.singleShot(0, …)` (a row must not tear itself down inside its own handler).
A **"Show completed (N)"** checkbox appends done tasks under a divider on the
open/todo/doing filters. The row-cards sit on a `Palette.recessed` panel (a shade
darker than `surface` on light themes, lighter on dark) so they read as raised.

**Colour** — reported bland (plain text, no colour signal beyond the priority dot/due
red) and given the same soft-pill treatment `src/ui/qss.py`'s unused `*Pill` QLabel
classes already defined for spam badges/banners (`success`/`warning`/`danger`/`info`,
each a `_soft` tinted background + the strong colour as foreground), just applied via
`setStyleSheet` on the actual interactive widgets instead of a static `QLabel`, since
the status cell has to stay a working dropdown: `_status_colors(p, status)` in
`tasks_window.py` maps **todo→info** (new, blue), **doing→warning** (active, amber),
**done→success** (green) for the status combo's own background; **urgent**/**high**
priority get the same pill (danger/warning), **normal**/**low** stay plain coloured
text so the row isn't wall-to-wall badges. Every row card's **left edge** carries a
3px priority-coloured border — the same convention `_KanbanCard` already used, now
shared so List and Board read as one system instead of List being all-text. Category
chips on Kanban cards got a matching soft-tinted pill (was flat coloured text); an
overdue Kanban due-badge gets the danger-soft pill too, not just red text.
`_KanbanColumn` headers are now tinted by the same status-intent colour instead of a
flat `p.chrome`. The Add button is the view's one `Primary` (accent) control. All of
this reads off the theme's palette, so it re-derives correctly for every accent/theme
combination and both light and dark — nothing here is a literal hex.

List context-menu **Add … to Tasks** → `_add_selected_to_tasks` (carries the message's first
colour category onto the task; refreshes view + rail). The **Overview**'s right column
("Agenda", `OverviewPane`, `tasks=` the shared store) leads with **Overdue** and
**Tasks due soon** (next 7 days) sections above the calendar; a row click emits
`open_tasks_requested` → `Sidebar.select_view_mode("tasks")`. `ReminderService.check_tasks` (shared 60 s timer)
fires `_plain_notify` once per task whose `remind_dt` has passed (deduped in
`_tasks_reminded`), titled "Task due" / "Task due soon" / "Urgent · task due". `bundle.py`
MANIFEST carries `tasks.sqlite3`. No sync — local only.

**Board view** — a **List / Board** toggle (two checkable `QPushButton`s in a
`QButtonGroup`, `TasksView._view_mode`, session-only — not a `Settings` field) swaps the
table for a Kanban layout: `_KanbanBoard` lays out one `_KanbanColumn` per `STATUSES`
entry, each holding draggable `_KanbanCard`s (title, category tag, priority-coloured left
border, a due badge that reddens once overdue). Dragging a card onto another column
(`QDrag`/`QMimeData`, payload `TASK_MIME = "application/x-bravamail-task"`, carrying the
task id) calls `TasksView._on_board_move` → `TaskStore.set_status` + `save()`. Board mode
ignores the sidebar's status filter (every status is already its own column — `_rebuild`
calls `store.all(category=…)` with no `filter_`) and hides the header row / Group-by /
Show-completed controls, none of which apply to a board; **Sort** still orders cards
within each column. Rebuilt from scratch on every `_rebuild()` (a fresh `_KanbanBoard`,
same as the list's `inner` panel) rather than reused, because `QScrollArea.setWidget`
deletes whatever widget it previously held — keeping one around across a List↔Board
toggle would leave a dangling reference the next time Board mode ran.

**Tasks on the Calendar** — `CalendarModel(tasks=)` (the same `TaskStore` `MainWindow`
already owns) synthesizes a read-only `CalendarEvent` (`source="task"`, uid
`f"task:{task.id}"`) for every **open** task with a due date, merged into
`all_events()` by `_task_events()` — not range-filtered there (a personal task list is
small), the views' own `events_for_day` does that. A date-only due (`Task.due_dt`'s
time is midnight) becomes an all-day banner entry (`start`=midnight local,
`end=start+1 day`, same convention `quick_add.py` uses); a due time becomes a 30-minute
timed block. `event_color`/`_hidden_key` treat `source="task"` like `"local"` (no
distinct colour — the theme accent, so no new raw-hex literal was needed) but still
give it its own **"Tasks"** row in `known_calendars()` so the sidebar checklist can
hide it like any other calendar. `week_view.py`'s existing `ev.source == "local"` drag
gate already makes these non-draggable for free, same as Google/CalDAV/ICS events.
Activating one (click, or "Open…") doesn't open `EventEditor` — `CalendarPane._edit`
special-cases `source == "task"` to `open_task_requested.emit()` →
`Sidebar.select_view_mode("tasks")` instead (an `EventEditor` read-only view had
nothing useful to show for something that isn't really a calendar event); the
right-click menu offers **Open in Tasks** and **Mark done** (`_complete_task` →
`TaskStore.set_status`) in place of the usual Join/Category menu.
`TasksView.tasks_changed` (already wired to refresh Overview and the sidebar's
category rail) also drives `CalendarPane.refresh_tasks()` so an edit made in the Tasks
view shows up on the Calendar without switching away and back.

## ClickUp integration (`src/clickup/`)

Bring-your-own-key, same shape as the AI assistant: a **personal API token**, pasted
once in **Settings → ClickUp**, stored in the **macOS Keychain** (service "Bravamail
ClickUp", `src/clickup/keychain.py`) — never in a file. `clickup_account.json`
(`ClickUpAccount{list_id,list_name,space_name,workspace_name}`) holds only which
**one ClickUp List** is the target, for display and for every call; picking it is a
Workspace → Space → List cascade of combo boxes (`_ClickUpPage`, `settings_window.py`)
that also flattens each Space's Folders into the List dropdown (`"<Folder> / <List>"`)
so a List nested in a Folder is reachable without a fourth combo. `src/clickup/client.py`
is a plain `urllib` client (mirrors `google_calendar.py`/`caldav_client.py` — no SDK, no
new dependency) that speaks only ClickUp's own vocabulary (raw dicts, millisecond
timestamps, 1-4 priority ints) and **never imports `Task`** — backend never imports from
`src/ui/` (see Architecture), so the dict↔`Task` conversion (`task_from_clickup`) lives
in `src/ui/tasks.py` instead, not in the client.

**View ClickUp tasks** — `TaskStore._external: list[Task]` (in-memory only, never
written to `tasks.sqlite3`) holds the target List's open tasks, `source="clickup"`,
refreshed by `ClickUpTasksController.sync()` (`src/ui/clickup_ctl.py`; 15-minute
throttle like `ContactsBridge.sync_carddav`, called on launch, poll tick, and
`force=True` after Settings closes) → `TaskStore.set_external_tasks(...)`. `TaskStore.all()`
merges `_tasks + _external` (skipping any external task whose id is already a *local*
task's `clickup_id` — see "Send to ClickUp" below — so a task doesn't show up twice
once its own round trip completes) so List/Board/the Calendar's `_task_events()` all
pick it up for free, no separate code path. A `source="clickup"` row/card in
`tasks_window.py` (`_TaskRow`/`_KanbanCard`) disables every editable control and the
delete button and swaps in an **"↗ Open in ClickUp"** button (`task.clickup_url`) —
`TaskStore.update`/`remove` would otherwise silently no-op on an id that was never
written locally, so the row must not let you try. `CalendarPane._show_event_menu`
likewise only offers **Mark done** on a task-event whose underlying `Task.source ==
"local"`. Disconnecting ClickUp clears `_external` back to `[]` exactly once
(`ClickUpTasksController._had_tasks`) rather than every idle poll tick.

**Send to ClickUp** — a *local* task's row gets a **paper-plane** button
(`_send_task_to_clickup` in `tasks_window.py`, shown only once
`load_clickup_account()`+a token both exist) that POSTs it to the target List
(`clickup_client.create_task`) and back-links the **same local task** to the result
(`clickup_id`/`clickup_url`, same idea as the email back-link fields) — a one-way copy,
not a move or a sync: the local task stays put and independently editable. Priority
maps directly (`PRIORITIES = ("urgent","high","normal","low")` is already ClickUp's own
1-4 order); status has no such mapping since ClickUp Lists define their own custom
status names — only the coarse `type` ("open"/"closed"/"custom") is reliable, so an
imported task's status is a best-effort "closed→done, open→todo, else→doing"
(`_clickup_status` in `src/ui/tasks.py`).

**Straight from an email** — the list context menu's **"Send N to ClickUp"** item
(`src/ui/menus.py`, right after "Add to Tasks") is `add_selected_to_clickup` in
`src/ui/dialogs.py`: it does what "Add to Tasks" does (a local `Task` per selected
message, with the usual email back-link) and then reuses `tasks_window.py`'s
`_send_task_to_clickup` on each one, so a failed/offline send still leaves the local
task behind instead of losing the click entirely. The menu item's own gate
(`load_clickup_account() is not None`) deliberately checks **only** the local
`clickup_account.json`, not `src.clickup.is_connected()`'s Keychain lookup — that
shells out to `/usr/bin/security`, and this menu gets rebuilt on *every* right-click,
so paying that cost there would add real latency to ordinary mail triage. A token
that's gone missing independently of the List config is a rare edge case;
`_send_task_to_clickup` already no-ops safely without one either way.
`src.clickup.is_connected()` (in `src/clickup/__init__.py`) is the shared "both a
token and a List are configured" check for the lower-frequency call sites
(`tasks_window._clickup_ready()`, gating the row-level Send button) where the
Keychain cost is fine.

## Diagnostics bundle (`src/diagnostics/bundle.py`, BRAV-18)

**Help → Collect Diagnostics** (`MainWindow._collect_diagnostics` → `dialogs.collect_diagnostics`)
runs `bundle.write_bundle(~/Downloads)` via `run_async`, then `open -R` reveals
`Bravamail-diagnostics-<YYYYMMDD-HHMMSS>.zip` in Finder; errors go through `friendly_error`.
GUI-free backend. `bundle.plan()` builds the **manifest** (`Entry{member, description,
produce}`) — the *only* source for both the zip (`write_bundle` / `build_bundle_bytes`) and
the feedback form's preview (`bundle.preview(plan())` via `feedback.diagnostics_preview`), so
they cannot drift. `_write_members` refuses any member not matching
`ALLOWED_MEMBER_PATTERNS`; the write is temp-file + `os.replace`, 0600.

Members: `README.txt`, `environment.json` (app/macOS/arch/Python/PySide6 versions — **no
hostname, user or home path**), `accounts-summary.json` (count + IMAP/SMTP host names only,
non-hostname strings become `(unrecognised)`), `settings.json` (`ALLOWED_SETTINGS_KEYS`:
bool/number/short enum word only — free text is **dropped, not masked**; a test asserts every
key exists on `Settings`), `telemetry.json` (`src.telemetry.snapshot_dict()`), and from the
log dir `logs/bravamail.log[.1-.3]`, `logs/crash.log`, newest 3 `logs/crash-*.log`. Log/crash
files are re-run through `redact(aggressive=True)` at bundle time (crash frames carry
`/Users/<name>` and aren't redacted at write time) plus a scrub of the local user/host name.
That user/host scrub is applied to log text only, not the generated JSON (a setting such as
`texts_source="mac"` would otherwise be mangled on a Mac whose host name contains "mac").
Never included: accounts.json, Keychain, pgp_secret.asc, known_keys.json, texts_debug.json,
any database/cache. **Adding a setting to the bundle = add it to `ALLOWED_SETTINGS_KEYS`
deliberately; adding a member = add its pattern to `ALLOWED_MEMBER_PATTERNS`.**
`tests/test_diagnostics_bundle.py` has the canary test (every zip member, raw / URL-encoded /
base64 / hex forms) with a negative control, and a 4×5 MB log timing test.

Feedback form: opt-in **Attach diagnostics** checkbox (default off) + a list of exactly what
is included; `feedback.compose_feedback(..., attach_diagnostics=)` is `build_feedback_email`
unchanged when False, and builds the zip inside the `run_async` worker when True. Help topic:
"Getting help with a problem". No `redact.py` changes were needed.

## Native notifications (`src/ui/native_notify.py`)

`NativeNotifier` (pyobjc `UserNotifications`) shows macOS banners with **Archive /
Reply / Snooze** buttons + click-to-open, category `BRAVAMAIL_MAIL`. `available()` is False
unless `sys.frozen` (or `BRAVAMAIL_NATIVE_NOTIFY=1`) — a `UNUserNotificationCenter` from an
unbundled dev process registers but never displays, so dev + tests fall back to the Qt
tray (`_tray.showMessage`). `MainWindow._init_native_notify` wires
`notifier.bridge.action` (a main-thread `QObject` signal marshalled off the Cocoa
callback via `QTimer.singleShot`) → `_on_native_notif_action` → `_notif_move` /
`_notif_snooze` / `_notif_reply` / open. `_notify_new_mail` sends the actionable one;
`_plain_notify` (reminders, follow-ups) sends a button-less one. **dep
`pyobjc-framework-UserNotifications` (darwin only, universal2 wheel — no lipo);
`Bravamail.spec` `collect_all('objc','Foundation','UserNotifications')`;
`src/app.py --self-test` imports them under a darwin guard.**

**Menu-bar status** — `MainWindow._refresh_tray_status` rebuilds the `QSystemTrayIcon`
context menu (`self._tray_menu`) + tooltip: "Next: <event> · in N min"
(`_next_upcoming_event` / `_relative_when`) and "<n> unread in your Inbox", each jumping
to the calendar / inbox, above Show Bravamail / Compose / Quit. Called from `_init_tray`, the
60 s `_check_event_reminders`, and `_update_dock_badge`.

## AI assistant (`src/ai`)

Bring-your-own-key. `AiConfig` (provider + model) is persisted in
`~/Library/Application Support/Bravamail/ai.json`; the **API key lives in the macOS
Keychain** (`security` generic-password items under service "Bravamail AI"), never in a
file. `src/ai/client.complete()` does one system+user turn against Anthropic / OpenAI
/ Gemini over stdlib `urllib` — no SDKs, no new deps. `src/ai/client.list_models()` is
a sibling GET against each provider's models endpoint (Anthropic `/v1/models`, OpenAI
`/v1/models` filtered to chat models via `_is_openai_chat_model`, Gemini `models?…`
kept to `generateContent`); `settings_window._AiPage` shows the **Model** field as an
editable `QComboBox` seeded from `models.KNOWN_MODELS` and calls `list_models` through
`run_async` on open / provider change / key save, falling back to the starter list on
error. Prompt builders are pure functions in `src/ai/tasks.py`. Everything is opt-in
per click and every UI surface is hidden unless a provider is configured
(`Settings → AI`).

Because the distributed app is **ad-hoc signed**, its code identity changes on every
rebuild, so after installing a new build macOS may show a one-time *"Bravamail wants to use
Confidential Information stored in your keychain"* prompt — click **Always Allow**. This
is expected; it is not a regression.

UI wiring: `ReadingPane` emits `ai_summarise_requested` / `ai_thread_summary_requested` /
`ai_reply_requested` / `ai_find_events_requested`; `MainWindow._ai_*` handlers run
`ai_complete` via `run_async` and render into the reading pane's result card
(`show_ai_result` / `show_ai_error`). Compose's format bar gets an "AI ▾" rewrite menu
and a "Coach" button. `CalendarPane.create_prefilled(...)` opens the event editor for
"Find events"; `CalendarPane.prep_requested` / `recap_requested` drive AI meeting prep.

**Rules from natural language** — `ai_tasks.compile_rules(request, *, folders,
categories=)` builds the prompt from `src.rules.models` (`FIELDS`/`ops_for`/`ACTIONS`/
`CHOICES`); `parse_ruleset_json(text, *, folders)` validates each field/op/action and
maps a `move`/`copy` folder name back to its raw, dropping anything unrepresentable →
`{"rules": [...]}` for `RuleSet.from_dict`. `RulesWindow` (when `ai_config` is passed
from `_open_rules`) shows **Describe a rule…** → `_describe_rule` runs `ai_complete` via
`run_async` and appends the drafted `Rule`s to the open ruleset for review (saved only
on Done).

**Cross-message AI** is gated by one setting, `ai_cross_message` (default on once a
provider is set): the Overview "Needs a reply" digest (`_ai_triage_overview`,
throttled + keyed by message-id), context-aware `_ai_draft_reply` (thread + related
mail + text attachments via `_gather_reply_context`), the automatic thread-summary
card on conversations of >4 messages, and meeting prep/recap. The **Coach**
(`ai_coach` / `ai_coach_on_send`) only ever sends the draft you wrote, so it sits
outside that gate.

## MCP server (`mcp_server/`)

A standalone, **read-only** MCP (Model Context Protocol) server over the mail/calendar
backend — `mcp_server/server.py`, six `@mcp.tool()`-decorated functions (`list_accounts`,
`list_folders`, `list_inbox_messages`, `search_messages`, `get_message`,
`list_upcoming_events`) built on the official `mcp` SDK's `FastMCP` (pinned `mcp>=1.6,<2`
in `pyproject.toml`'s `mcp` extra — **mcp 2.x renamed `FastMCP` to `MCPServer` with a
different API**; don't let a bare `pip install mcp` silently jump majors here).
**Not part of the shipped `Bravamail.app`** — it's a separate entry point that imports
`src/search` and `src/calendar` directly, which works with zero glue precisely because
those packages are already GUI-toolkit-free (see Architecture) and don't need Qt or a
running Bravamail process; it reads the same `accounts.json` / Keychain-backed Google
connection the app itself uses. `mcp_server/README.md` has Claude Desktop / Claude Code
wiring instructions. `_resolve_profile(account)` (blank → the only configured account,
or an error naming the ambiguity/typo) and `_session_for(account)` (one fresh
`SearchSession` per tool call, closed in a `finally` — simplest correct thing for
infrequent calls, no shared connection state to go stale between them) are the two
pieces of glue everything else sits on. `get_message` decodes RFC 2047 headers via the
existing `src/email_fields.py::as_plain_str` (reused, not reimplemented) — skipping
that left `Subject`/`From` as raw `=?UTF-8?B?...?=` encoded-word garbage for any
non-ASCII header. `tests/test_mcp_server.py` covers the pure logic (`pytest.importorskip
("mcp")`-gated, matching this repo's existing pattern for optional heavy deps like
`pytestqt`) — no live IMAP/Google calls in the automated suite, only manual smoke
testing has exercised those.

## Texts (`src/messages/`, `src/ui/texts_view.py`)

The **Texts** sidebar view (fourth segment) has a switcher over two sources, remembered in
`Settings.texts_source`:

- **Messages on this Mac** (iPhone users) -- `chatdb.py` reads the Messages app's
  `~/Library/Messages/chat.db` read-only (needs **Full Disk Access**; a denial is a
  `MessagesAccessError` with plain-language text), `send.py` sends via `osascript` with the
  text/recipient as **argv**, never interpolated into the script (needs Automation +
  `NSAppleEventsUsageDescription` in `Bravamail.spec`). `names.py` (pure) maps handles to
  `ContactStore` names by last-10-digits / email. `MessagesView` polls every 8 s **only
  while visible**.
- **Android phone** -- Google's own **Messages for web** (messages.google.com/web) hosted
  in a platform web view: `src/ui/android_messages.py` (a thin Reload/Unpair bar +
  unread/paired tracking) over `src/ui/webpane.py` (`create_web_pane()` -- the
  per-platform backend: **macOS = system `WKWebView` via pyobjc**, hosted with
  `QWindow.fromWinId` + `createWindowContainer`; anything else = `UnavailableWebPane` until
  a Windows backend (WebView2 / QtWebEngine) is added behind the same `WebPane`
  interface). `src/messages/web_client.py` is the pure part: `is_signed_in(url)`,
  `UNREAD_JS` + `parse_unread` / `page_url`, `DIAGNOSTIC_JS`. The page is a **single-page
  app**, so sign-in changes the URL with no navigation event -- every poll (10 s) returns
  `location.href` along with the unread count. Pair once via Messages → Device pairing →
  QR code scanner; Google shows the phone's contact names itself. Unread = the page title's
  `(N)` if present, else rows in `mws-conversation-list-item` flagged unread -- **the DOM
  selector is a best guess**: with `BRAVAMAIL_TEXTS_DEBUG=1` the view writes
  `texts_debug.json` (title / URL / first rows' HTML) to the config dir so the selector can
  be checked against the real page. Count -> `TextsView.unread_changed` (mac + android) ->
  `Sidebar.set_texts_unread` ("Texts (3)"). `Settings.texts_android_paired` makes
  the page load at launch (4 s after) so the badge works without opening the tab; a
  never-paired Mac stays off the network until the tab is opened. Why not
  QtWebEngine (the first attempt): +550 MB and it breaks code signing. Why not a native
  protocol client: the only maintained one (mautrix `libgm`) is AGPL-3.0 -- Bravamail is
  closed source and distributed, so it can't contain it. The WKWebView navigation-policy
  delegate is deliberately **not** implemented (its completion block needs pyobjc signature
  metadata and crashed); links Google opens in a new tab go to the user's browser via
  `createWebView...`.

## Local telemetry (`src/telemetry`, `src/diagnostics`) -- BRAV-19

GUI-free, stdlib-only SLI counters + duration histograms; nothing leaves the Mac, no
message content. `src/diagnostics/paths.py::log_dir()` (`$BRAVAMAIL_LOG_DIR` else
`~/Library/Logs/Bravamail`, 0700) is the shared leaf the log (BRAV-16) and snapshots use.
Metrics are `Metric` constants in `src/telemetry/names.py` (`M.POLL_FETCH_OK`, …; the 14
registry names) -- **never a string at a call site** (a str raises `TypeError` under
pytest only (never for `BRAVAMAIL_DEBUG=1`), is logged once and ignored otherwise; an AST test guards
`src/`). Labels are only the closed `FolderKind` / `Reason` enums. API: `counter(M.X).inc(n,
label=)`, `with timer(M.X, label):` or `.start()/.stop()/.cancel()`, `observe_ms`,
`failure(M.X, exc, context="fixed word", expected=)` (counts + deduped WARNING carrying only
the exception class name, the `Reason` and the fixed `context` -- **`str(exc)` is never logged**;
never put addresses/subjects in `context`). One global lock, fixed histogram buckets, no cycles -- keep hot paths that way.
`start()` (in `src/ui/app.py::main`) runs a daemon `telemetry-snapshot` thread that
atomically writes `<log_dir>/telemetry/telemetry-YYYYMMDD.json` (schema 1, sessions per day,
newest 7 days kept); `shutdown()` (aboutToQuit) writes `clean_exit=true` and one INFO
summary line; the `atexit` fallback is `flush_on_exit()`, which flushes but never marks clean.
`idle.reconnect.count` counts only reconnects that follow a failed round. `src/app.py` imports `src.telemetry` first so startup is timed from process entry.
Sites: `poll.fetch.*` (`MailListController.load_folder` background head fetch,
`NewMailNotifier.check_inbox`), `folder.open.first_paint` (`begin_first_paint` in
`_on_folder_selected` → first `show_rows`), `idle.reconnect.count` (`IdleWatcher._run`),
`send.smtp.*` (`smtp_client.send_message`), `outbox.*` (`OutboxController.process_outbox`),
`calsync.run.*` (`sync_once` wrapper), `ai.call.fail` (`ai.client.complete`). The unhandled-
exception / unclean-exit counters are registered but incremented by BRAV-16. Tests: a conftest
autouse fixture points `BRAVAMAIL_LOG_DIR` at a temp dir and resets telemetry per test.
**BRAV-39 additions (registry is now 31 names: 30 counters/timers + 1 gauge, see `names.py`).**
`poll.fetch.*` = the head poll **tick** of the visible folder only (one sample per tick);
`poll.deep.*` = the background deep pass, `poll.inbox_check.*` = `NewMailNotifier.check_inbox`'s
off-screen Inbox fetch, `folder.open.fail` = a user-opened folder's live fetch failing.
`poll.fetch.duration_ms` times the live top-page fetch (open + tick, not deep).
`folder.open.first_paint.duration_ms` is labelled by `PaintOrigin` (`cache` | `live`), no longer by
folder kind. New failure counters (all via `telemetry.failure(M.X, ...)`): `scan.fetch.fail`,
`idle.round.fail`, `idle.capability.fail`, `carddav.sync.fail`, `carddav.parse.fail`,
`clickup.sync.fail`, `account.connect.ok/fail`, `ai.call.ok`, and `outbox.store.fail` (pass
`label=OutboxOp.<load|scan|write|read|remove|bump|reschedule>`). Gauges are a third metric kind
(`telemetry.gauge(M.X).set(n)`, snapshot key `gauges`); `outbox.stuck.count` = queued items with
`tries >= STUCK_TRIES` (3) plus items dropped this pass for a missing account. calsync per-object
problems are logged as `calsync.object` (uncounted); `sync_once` counts `calsync.run.fail` once per
run. The registry-size tests (`tests/test_telemetry_core.py`, `test_telemetry_snapshot.py`) must be
bumped deliberately with any new name.

## Logging, redaction & crash capture (`src/diagnostics`, BRAV-16 / ADR-008)

`src/diagnostics` is GUI-free and stdlib-only. `log_setup.configure_logging()` (called first in
`src/ui/app.py::main`) attaches **one shared** rotating handler (`~/Library/Logs/Bravamail/bravamail.log`,
5 MB x 3, dir 0700 / files 0600; `BRAVAMAIL_LOG_DIR` overrides the folder, `BRAVAMAIL_DEBUG=1` = DEBUG +
stderr) to **both** the `src` logger (every existing `getLogger(__name__)` inherits it) and `bravamail`
(new app-level code uses `bravamail.<area>`). Both keep `propagate=True`; no root handler; third-party
loggers are deliberately not in the file. Idempotent; `shutdown_logging()` detaches (tests only).

- **Redaction** -- `redact.redact(text, aggressive=)` owns the 10 patterns (BRAV-18 reuses it with
  `aggressive=True` for pattern 10). `RedactingFormatter` redacts the *final rendered line* (message, args,
  traceback); `RedactingFilter` rewrites the record (message with args applied) for other handlers.
  **Never log `str(exc)`** -- use `redact.describe_exc(exc)` (class + sanitised, truncated message) or
  `exc_info=`. Never put message content (subjects, addresses, snippets) in a log call.
  BRAV-41/40 added: `Cookie:`/`Set-Cookie:` (whole rest of line), GitHub (`ghp_/gho_/ghu_/ghs_/ghr_/github_pat_`)
  and Slack (`xox[abprsoe]-`) tokens, URL-encoded `token%3D…` pairs, `AUTH PLAIN|LOGIN|…` base64 lines, and
  `/Users/Jane Doe/x` -> `~/x` (a spaced name is consumed up to the next `/`, quote, newline or `: , ; ) ]`; an unquoted bare `/Users/Jane Doe is the owner` is therefore over-masked to `~`, accepted).
  The accepted false-positive/negative trade-offs are listed in the `redact.py` module docstring. New patterns
  carry a literal pre-filter (`_NEEDLES`) -- keep the 5 MB bundle timing test green when adding patterns.
  The default `sys.excepthook`/`threading.excepthook` chain now prints a *redacted* traceback to stderr
  (`hooks._print_redacted`; a custom previous hook is still called untouched). `texts_debug.json` is written
  0600 via `web_client.write_diagnostic_file`.
- **Hooks** -- `hooks.install_hooks` wraps `sys.excepthook`, `threading.excepthook`, `sys.unraisablehook`
  (guarded + re-entrancy-proof, chain to the previous hook) and runs `faulthandler` into `crash.log`, held
  open for the process lifetime. Next launch moves a non-empty `crash.log` to `crash-<UTC>.log` (newest 3
  kept; BRAV-18's bundle must accept `crash.log` and `crash-*.log`). No `gc`, timers or Qt in there.
- **Clean-exit marker** -- `session.running` is written at launch and deleted by `mark_clean_exit()` on
  `aboutToQuit`; a surviving marker whose pid is gone = "previous session did not exit cleanly".
  `mark_clean_exit()` calls the (idempotent) telemetry shutdown itself first, so slot order is irrelevant.
- **Telemetry is optional** -- `diagnostics/_telemetry.py` is a guarded adapter (`bump`,
  `register_sanitiser`) that no-ops when `src.telemetry` is absent.
- **Qt** -- `src/ui/qt_logging.py` routes Qt messages to `bravamail.qt` (module-level handler, thread-local
  re-entry guard, repeat suppression: first 3 then every 100th).
- **`run_async`** logs on the worker thread: exactly one record per failure -- **WARNING** when `on_error`
  is set (class + sanitised message, no traceback; PM to confirm the level), **ERROR with traceback** when it is `None`. `on_error` still fires.
- `BRAVAMAIL_TEXTS_DEBUG=1` writes only title, URL (no query) and a row count (`web_client.sanitise_diagnostic`).
- `tests/conftest.py` points `BRAVAMAIL_LOG_DIR` at a tmp dir (session + per test) and calls
  `shutdown_logging()` / `uninstall_qt_message_handler()` after every test.

