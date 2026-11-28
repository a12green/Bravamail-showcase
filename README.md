# Bravamail

("tidy" in Maltese) — a standalone macOS email + calendar client: browse and search an
entire IMAP mailbox, triage it fast from the keyboard (archive/delete/flag/move with
undo), compose/reply/forward, and a built-in calendar with a draggable week grid, Google
Calendar + CalDAV sync, and one-click meeting-invite replies. Three-pane layout
(folders · message list · reading pane) built on **PySide6/Qt**, with a native menu bar,
light/dark following your Mac, and a ⌘K command palette.

### Keyboard

`j`/`k` move (and open) · `Return`/`o` open · `e` archive · `#`/`⌫` delete · `u` read
· `s` flag · `v` move · `r`/`a`/`f` reply / reply-all / forward · `⌘N` compose · `/`
search · `⌘K` command palette · `⌘Z` undo · `⌘R` refresh · `g i` / `g t` / `g j`
jump to Inbox / Sent / Junk · `?` full list.

## Running from source (development)

Requires Python 3.11+.

```bash
./run_dev.sh
```

Creates `.venv`, installs the project (PySide6 included), and launches the app.
To launch an existing environment only: `.venv/bin/python -m src.app`. To check that
the optional subsystems import (crypto, numpy/model2vec, pyobjc) without opening a
window: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m src.app --self-test`.

Two optional extras are not set up by `run_dev.sh`:

- **On-device semantic search** (the "Meaning" search scope, Similar, reply
  suggestions) needs the embedding model, fetched once with
  `.venv/bin/python packaging/fetch_embedding_model.py` (about 31 MB, needs network).
  Without it the rest of the app works normally.
- **Google sign-in** (Calendar, and Gmail sign-in) needs a bundled OAuth client; see
  "One-time Google Calendar OAuth setup" below.

Tests:

```bash
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest        # Qt tests run headless (offscreen) automatically
```

Dependencies are declared in `pyproject.toml` and installed automatically: `PySide6`
(Qt UI), `certifi` (bundled TLS root certificates), `caldav`, `pyspellchecker`,
`vobject`, `python-dateutil`, `cryptography`, `PGPy`, `numpy`, `model2vec`, and on macOS
the `pyobjc` UserNotifications/WebKit bindings. Optional extras: `test` (pytest,
pytest-qt), `build` (PyInstaller) and `mcp` (the read-only MCP server in `mcp_server/`),
e.g. `.venv/bin/pip install -e ".[test,mcp]"`.

## Setting up an account

In the app, click **Settings…** at the top of the sidebar, which opens one
window with a category list on the left — **Preferences**, **Accounts**,
**CalDAV**, **Google Calendar**. On the **Accounts** category, add:
- **IMAP host/port** — e.g. `imap.gmail.com` / `993` for Gmail, or your
  provider's IMAP settings.
- **Username** — your full email address.
- **Password** — for providers with 2FA (Gmail, iCloud, etc.) this must be an
  **app-specific password**, not your normal login password.
- **SMTP host/port** — required to send mail. A placeholder guess appears as
  you type the IMAP host, but always check your provider's docs — it doesn't
  always follow the `imap.`/`smtp.` naming pattern.
- **Display name** and **Aliases** (optional) — a display name rides along as
  the sender's name; each alias (one per line) is another address that reaches
  this account. Mail to an alias counts as addressed to you, and the compose
  window gains a **From** menu to send as any of them.

**Gmail**: pick **Gmail** in the **Quick setup** row of the Accounts page (other
tiles: Yahoo Mail, Outlook.com, iCloud Mail, Other (IMAP)) — it fills in
Gmail's IMAP/SMTP host and port automatically and opens
[Google's App Passwords page](https://myaccount.google.com/apppasswords) in
your browser. Turn on 2-Step Verification if prompted (Google requires it for
App Passwords), generate a new one, then paste it into the **Password**
field instead of your normal Google password. Gmail no longer accepts your
regular account password for IMAP/SMTP, so an App Password is required
either way.

Click **Test Connection** to verify (checks IMAP and SMTP separately) before
saving. Credentials are stored locally in `~/Library/Application
Support/Bravamail/accounts.json` (plaintext, permissions restricted to
your user account only) — this file is per-Mac and is *not* included when you
copy the `.app` to another machine, so you'll re-enter accounts there.

## Using the app

- **Toolbar**: above the message list — the **Direct/Newsletters/
  Notifications** switcher (Inbox only, see below), **Compose**, **⟳**
  (refresh), then the organize actions (Delete/Archive/Move/Flag/
  Read-Unread), and **Search…** at the end of the row. **Settings…** lives
  at the top of the sidebar instead, above the account dropdown.
- **Resizing**: drag the thin divider between the message list and the
  reading pane left or right to resize them.
- **Favourites**: right-click any folder → **Add to Favourites** to pin it to
  a section at the top of the sidebar (like Outlook). Right-click a favourite
  to remove it or move it up/down. Favourites are per-account; a pinned folder
  still appears in the full folder list below.
- **Browse**: pick an account from the sidebar dropdown (connects
  automatically — the account marked ★ default in Settings → Accounts
  connects automatically on launch), then click a folder to see its
  messages, newest first (**Load more** paginates), each separated from the
  next by a faint background line. The From column shows the sender's
  display name before their address (e.g. "Sarah Chen \<sarah@example.com\>"),
  falling back to the bare address for senders that don't set one. The
  Folder column only shows up for Search results (which can span multiple
  folders) — it's hidden while browsing a single folder. Each message
  shows a one-line preview of the
  body on its own line directly under the subject (a small arrow next to
  the row toggles it, though there's nothing else to expand). Right-click a
  message to mark it read/unread directly from the list. Replies to the
  same message thread
  (matched via the `Message-ID`/`References`/`In-Reply-To` headers) are
  grouped under a single collapsible row showing the reply count — click the
  disclosure triangle to expand it. Selecting a group and clicking
  Delete/Archive/Move/Flag/Read-Unread applies to every message in it. A
  thread's reply count only reflects messages currently loaded in this view
  — an older reply beyond a "Load more" page boundary, or in a folder/search
  scope not currently loaded, isn't counted until it's loaded too. Turn this
  off in **Settings…** → **Preferences** to go back to a flat, ungrouped
  list.
- **Direct / Newsletters / Notifications inbox**: the Inbox splits into
  three views, a switcher above the message list toggles between them:
  - **Newsletters** — mail with mailing-list headers (RFC 2369
    `List-Unsubscribe`/`List-Id`, or `Precedence: bulk`). Checked first —
    the most literal, reliable signal — so it wins even over a generic
    sender address.
  - **Notifications** — everything else that isn't a real, personal message
    to you: a generic/automated sender address (`no-reply@`, `support@`,
    and similar role accounts), mail not addressed to you (not in To or
    Cc), or anything that scores as spam/review from the same scanning
    engine the Cleanup tab uses (full message body, not just headers —
    reused as-is, so the two never disagree). This is a catch-all, so a
    phishing email and an ordinary shipping confirmation can both land here.
  - **Direct** — everything left over: addressed to you, from a real
    sender, not flagged as spam/review. The default view.

  Since a view only shows a subset of what's actually in the folder, one
  fetched page can land almost empty on screen (e.g. a page that's mostly
  newsletters, viewed under Direct). When that happens the app automatically
  keeps fetching further pages in the background until either the visible
  list fills up, the folder runs out of mail, or a safety cap is hit (so a
  folder that's almost entirely filtered out of the current view won't
  silently pull the whole thing in one go) — click **Load more** afterward
  if you want to keep going past that point.

  The sender/mailing-list/addressed-to-me checks only need headers, so they
  apply the moment a message loads — no waiting on a scan. The spam/review
  score is the only thing that arrives later: newly-loaded messages appear
  in Direct immediately (unless one of the header checks already routes
  them elsewhere) and can still move to Notifications a moment later once
  body scoring finishes in the background. Each message is only ever
  scored once — the result is saved to disk per account, so re-opening the
  Inbox (or relaunching the app entirely) never re-scores a message you've
  already seen; only genuinely new mail — or a message you correct with
  **Not spam** / **Block** / **Report phishing**, which re-scores just that
  one message — triggers a scan. Only applies to
  the Inbox — other folders and Search results always show one flat list.
  Turn this off in **Settings…** → **Preferences** to go back to a single
  unfiltered Inbox list. The "addressed to me" check counts the account's
  main address **and any aliases** you add under **Settings… → Accounts**.
- **Search**: click **Search…** for the full criteria form — Words/From/To
  (each independently includable or excludable, comma-separated for multiple
  values), a **Read status** filter (All/Unread only/Read only), an
  attachment filter (presence and filename/extension pattern, e.g. `*.pdf`),
  and which folders to search. Results replace the message list with a
  "Search results — [Clear]" banner; **Export CSV…** saves them.
  **Note for Gmail**: every message already appears under `[Gmail]/All Mail`
  regardless of labels, so searching all folders shows duplicates — usually
  select just `[Gmail]/All Mail` (plus `[Gmail]/Trash`/`[Gmail]/Spam` if you
  want those too).
- **Read**: click a message to open it in the reading pane (marks it read).
  HTML emails render formatted — bold/italic/underline, headings, bulleted/
  numbered lists, blockquotes, text/background color, and clickable links —
  not raw tags or stripped plain text. Tables (common in data-heavy emails
  like reports and invoices, and in table-based newsletter layouts) render
  as a real bordered grid with genuinely aligned columns, including
  per-cell color; a table with many columns can be wider than the reading
  pane, in which case widen the pane by dragging the divider next to it. A
  cell's own inline formatting (bold/links/nested tags) is flattened to
  plain text — only its color and `<th>` bold carry through. Images
  embedded in the message (`cid:` references) show automatically; remote
  images (loaded from a URL, the classic tracking-pixel privacy risk) are
  hidden by default behind a "N images hidden for privacy — **Show
  images**" banner, per message. No CSS/layout beyond the above is applied,
  by design. **Reply** / **Reply All** / **Forward** open a compose window
  pre-filled with quoted text and (for forwards) the original attachments.
- **Organize**: select one or more messages, then **Delete**/**Archive**
  (auto-detects your Trash/Archive folder via IMAP SPECIAL-USE, or by name),
  **Move to…** any folder, **Flag**, or **Read/Unread**. Delete/Archive/Move
  show a confirmation dialog first. You can also drag a selected message (or
  a multi-selection) straight onto a folder in the sidebar to move it there
  — no confirmation dialog for drag-and-drop, since dropping onto a specific
  folder is already a deliberate, visible action. While browsing your
  Junk/Spam folder specifically, a **Not Spam** button appears in the
  toolbar (and as a right-click option) to move the selected message(s)
  straight back to the Inbox.
- **Compose**: click **Compose** for a new message; attach files, then Send.

Attachment filtering matches by presence and filename/extension pattern only
— it does not search text inside attachments. A search with only an
attachment filter (no words/from/to) has to check every message in the
selected folders individually and will be slower on large mailboxes; adding
a word/from/to filter narrows the search on the server first and is faster.

## Calendar

Switch to **Calendar** in the sidebar for a month view, merging events from
three sources (color-coded: your accent color for local, Google-blue for
Google, orange for CalDAV):

- **Local events**: click a day (or **+ New Event**) to create one; click an
  existing local event to edit or delete it. Stored in a local SQLite
  database, no account needed.
- **Meeting invites**: opening an email with a calendar invite (`.ics`
  attachment) shows an Accept/Tentative/Decline banner in the reading pane.
  Responding saves the event locally and emails a reply back to the
  organizer.
- **Google Calendar**: **Settings…** → **Google Calendar** →
  **Sign in with Google** — this needs a one-time OAuth setup first (see
  below), unlike mail (App Passwords) and other CalDAV providers. Google's
  CalDAV API only accepts OAuth 2.0; a username/App Password gets a hard 401
  there even though the exact same App Password works fine for IMAP/SMTP —
  confirmed by testing, not a guess. Once signed in it's automatic: events
  show up in Google-blue on the calendar grid, refreshed on every launch and
  month change, no further steps.
- **CalDAV**: **Settings…** → **CalDAV** to add a server connection (URL,
  username, password) — independent of your mail accounts, since CalDAV
  endpoints are often a different host. For iCloud, use
  `caldav.icloud.com` with an app-specific password; check your provider's
  docs for Fastmail/Nextcloud/others. (Not for Google — use the **Google
  Calendar** category instead, per above.) CalDAV events are read-only, except
  for one CalDAV calendar you can choose for two-way sync with your local
  events (Settings → Calendar). Google events are always read-only.

### One-time Google Calendar OAuth setup

Google requires every app to have its own registered OAuth client. This is a
one-time setup done by whoever builds/maintains the app, not by each person who
uses it. Sign-in uses the PKCE flow with a bundled client:

1. In [Google Cloud Console](https://console.cloud.google.com/), create a
   project (or use an existing one).
2. **APIs & Services → OAuth consent screen**: set it up (External is fine
   for personal use; add your Google account as a test user while it's in
   "Testing" mode — Google only lets test users sign in until the app is
   verified).
3. **APIs & Services → Enabled APIs → Enable APIs** and turn on the
   **Google Calendar API**.
4. **APIs & Services → Credentials → Create Credentials → OAuth client ID**,
   application type **Desktop app**.
5. Copy `packaging/google_client.example.json` to `packaging/google_client.json`
   (excluded from version control; never commit it) and fill in `client_id` and
   `client_secret`. Or point the `BRAVAMAIL_GOOGLE_CLIENT_JSON` environment
   variable at such a file outside the repo. `build_app.sh` bundles it into the app.

Without a bundled client, **Connect Google Calendar** fails unless you paste your
own client under **Use your own OAuth client (advanced)** on the same Settings page.
The first sign-in for each Google account shows Google's "unverified app" warning
(expected while the consent screen is in Testing mode) — click through it, then
approve access.

## Cleanup

Switch to **Cleanup** in the sidebar to scan a folder for spam/junk senders
and review the results right here, instead of the old model (from the
sibling `email-cleanup-tool` project) of only emailing a digest report.

- Pick a **Folder**, adjust **Spam threshold**/**Review threshold** if you
  want (0–1 sliders; a sender's mean score across their messages has to
  clear a threshold to land in that bucket), optionally enable **Treat
  non-Latin script as extra spam signal**, then click **Scan**. Scans up to
  500 of the folder's most recent messages, scoring each with the same
  heuristics-plus-lexical-scoring pipeline `email-cleanup-tool` uses
  (suspicious phrases, mismatched link text/destination, SPF/DKIM/DMARC
  fail markers, sender-address entropy, suspicious TLDs, and more), then
  groups the results by sender.
- Each row shows the sender's bucket (Spam/Review/Likely safe,
  color-coded), mean score, message count, and its top reasons. Click
  **Move to…** on a row to move that sender's messages to another folder
  (uses the same folder picker as the Mail toolbar) — the row disappears
  once the move succeeds.
- Threshold/toggle changes are saved automatically and persist across
  restarts. Nothing is scanned or moved automatically — this is a
  click-to-scan, click-to-move tool, not a background job.
- Not included (yet): List-Unsubscribe detection/handling, persistent
  sender-history/trend tracking across scans, and automatic moves — each
  scan is a fresh read-only pass until you act on a row.

## Preferences

**Settings…** → **Preferences**:
- **Theme** — eight complete, self-contained looks (Midnight Neon, Glacier,
  Dracula Night, Solar Flare, Forest Canopy, Sunset Boulevard, Deep Ocean,
  Rose Quartz), each with its own background/surface/text colors and a
  matching accent, independent of Appearance. Pick **Default** to fall back
  to the Appearance/Accent controls below instead. Applied immediately on
  Apply.
- **Appearance** (System/Light/Dark) and six accent colors
  (indigo/teal/rose/amber/emerald/slate) — used when Theme is set to
  Default; applied immediately on Apply.
- **List density** — Comfortable (3-line rows with a preview) or Compact
  (2-line rows).
- **Message list text size** — the message-list row font, 10–24 px (13 =
  same as the sidebar); row height grows to match.
- **Message text size** — the reading-pane body font, 11–28 px (default 16).
  Scales the whole message, including marketing emails that hard-code a tiny
  size.
- **Mark messages as read when opened** — uncheck to leave messages unread
  when you open them; right-click a message any time to toggle its read
  status regardless of this setting.
- **Group messages by conversation** — on by default; uncheck to go back to
  a flat, ungrouped message list.
- **Split Inbox into Direct / Newsletters / Notifications** — on by
  default; uncheck to go back to a single unfiltered Inbox list with no
  spam scoring.
- **Check for new mail** — Off (default) / 1 / 5 / 15 / 30 minutes. When
  set, periodically reloads the currently open folder to pick up new
  messages; doesn't touch active search results.

## Architecture

[`docs/architecture.svg`](docs/architecture.svg) shows how the UI and backend packages import
each other, which local stores they use, and which outbound services they connect to (mail,
calendar, Keychain, AI providers, ClickUp, PGP key lookup, Google Messages web). Each arrow is
checked against the code by `python3 docs/architecture.py --check`; see
[`docs/architecture.md`](docs/architecture.md) for how to read it.

![Bravamail architecture](docs/architecture.svg)

## Building the standalone .app

```bash
./packaging/build_app.sh
```

Produces `dist/Bravamail.app` — a self-contained bundle with Python and
all dependencies embedded, so **no Python install is needed on the Mac you
copy it to**. As its last steps the script also installs the app into
`/Applications` (quitting a running Bravamail first; skip with
`BRAVAMAIL_SKIP_INSTALL=1`) and rebuilds `Bravamail.zip` in the repo root for
copying to another Mac.

Two things to know about the build:

- **Architecture**: the bundle is **universal2** — one app that runs on both
  Intel and Apple Silicon Macs (macOS 11 Big Sur or newer). The build script
  fattens the few non-universal dependencies automatically and verifies the
  finished app launches under both architectures.
- **Gatekeeper**: the app is ad-hoc signed (not notarized), so macOS will
  still flag a copied app as being from an unidentified developer or
  "damaged". On the Mac you copied it to, before the first launch, run:

  ```bash
  xattr -cr /path/to/Bravamail.app
  ```

  This clears the quarantine flag macOS sets on files transferred from
  another machine. After that, double-clicking works normally.
