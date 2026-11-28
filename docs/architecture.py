#!/usr/bin/env python3
"""Generate docs/architecture.svg and verify every drawn arrow against the code.

Usage (from the repo root):
    python3 docs/architecture.py           # verify, then regenerate docs/architecture.svg
    python3 docs/architecture.py --check   # verify arrows only, write nothing
    python3 docs/architecture.py --audit   # list real import edges between drawn packages
                                           # that the diagram does not draw (informational)

The diagram is hand-laid-out here (NODES, EDGES, DATA_EDGES). ``--check`` parses every
module under ``src/`` and ``mcp_server/`` with ``ast`` and fails if:

* a drawn import arrow has no matching import in the code;
* a drawn store or external arrow has no matching marker string in its source file
  (a SQLite file name, an HTTP/IMAP/SMTP client import, or the Keychain tool path);
* any module outside ``src/ui`` and ``src/app.py`` imports ``src.ui``.

Limit (documented in docs/architecture.md): ``--check`` does NOT fail on a real import
between two drawn packages that has no arrow. Such edges are listed by ``--audit``.
Pure stdlib; no Qt, no third-party packages.
"""
from __future__ import annotations

import ast
import collections
import pathlib
import sys
from xml.sax.saxutils import escape

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "architecture.svg"

# id -> (x, y, w, h, title, subtitle, kind)
NODES: dict[str, tuple] = {
    # row 0: entry point and the tasks store (written by src/ui/tasks.py)
    "app":       (540, 14, 220, 42, "src/app.py", "entry point", "entry"),
    "tasks":     (1040, 14, 170, 42, "tasks.sqlite3", "tasks (written by src/ui)", "store"),
    # row 1: the Qt front end
    "ui":        (20, 78, 1260, 52, "src/ui", "PySide6 / Qt front end", "ui"),
    # row 2: packages the UI drives directly
    "search":    (20, 156, 136, 58, "src/search", "IMAP", "backend"),
    "send":      (170, 156, 136, 58, "src/send", "SMTP", "backend"),
    "calendar":  (320, 156, 136, 58, "src/calendar", "Google, CalDAV, ICS", "backend"),
    "cleanup":   (470, 156, 136, 58, "src/cleanup", "spam scoring", "backend"),
    "rules":     (620, 156, 136, 58, "src/rules", "mail rules engine", "backend"),
    "export":    (770, 156, 136, 58, "src/export", "mbox / EML archive", "backend"),
    "ai":        (920, 156, 136, 58, "src/ai", "AI + embeddings", "ai"),
    "mcp":       (1070, 156, 136, 58, "mcp_server/", "read-only MCP", "entry"),
    # row 3: integrations, local index, settings
    "contacts":  (20, 290, 136, 58, "src/contacts", "CardDAV, harvested", "backend"),
    "clickup":   (170, 290, 136, 58, "src/clickup", "task sync", "backend"),
    "crypto":    (320, 290, 136, 58, "src/crypto", "PGP / S/MIME", "backend"),
    "messages":  (470, 290, 136, 58, "src/messages", "Texts on this Mac", "backend"),
    "settings":  (620, 290, 136, 58, "src/settings", "settings bundle", "backend"),
    "cache":     (770, 290, 136, 58, "src/cache", "local index (FTS5)", "cache"),
    "embed":     (920, 290, 136, 58, "embed_index.py", "vector index", "cache"),
    # row 4: shared lower layer
    "accounts":  (20, 410, 136, 58, "src/accounts", "account profiles", "backend"),
    "diagnostics": (170, 410, 136, 58, "src/diagnostics", "logs, bundle", "backend"),
    "telemetry": (320, 410, 136, 58, "src/telemetry", "counters, timers", "backend"),
    "secrets":   (470, 410, 136, 58, "src/secrets", "Keychain wrapper", "backend"),
    "net_ssl":   (620, 410, 136, 58, "src/net_ssl.py", "TLS context", "backend"),
    "release_notes": (770, 410, 136, 58, "release_notes.py", "in-app notes", "backend"),
    # row 5: SQLite stores
    "contacts_db": (20, 510, 136, 50, "contacts.sqlite3", "contacts store", "store"),
    "calendar_db": (320, 510, 136, 50, "calendar.db", "events, sync state", "store"),
    "mail_cache": (770, 510, 136, 50, "mail_cache", "message summaries", "store"),
    "search_index": (920, 510, 136, 50, "search_index", "FTS5 index", "store"),
    "embed_index": (1070, 510, 136, 50, "embed_index", "vectors", "store"),
    # row 6: external services
    "imap":      (20, 600, 136, 50, "IMAP server", "mail (read)", "external"),
    "smtp":      (170, 600, 136, 50, "SMTP server", "mail (send)", "external"),
    "google":    (320, 600, 136, 50, "Google APIs", "calendar, OAuth", "external"),
    "caldav":    (470, 600, 136, 50, "CalDAV server", "calendar sync", "external"),
    "ics":       (620, 600, 136, 50, "ICS feeds", "read-only subscriptions", "external"),
    "keychain":  (770, 600, 136, 50, "macOS Keychain", "via /usr/bin/security", "external"),
    "ai_providers": (920, 600, 136, 50, "AI providers", "Anthropic, OpenAI, Gemini", "external"),
    # row 7: outbound HTTPS services reached from the packages above (BRAV-98)
    "clickup_api": (170, 680, 136, 50, "ClickUp API", "task sync (HTTPS)", "external"),
    "wkd":       (320, 680, 136, 50, "WKD key servers", "PGP key lookup (HTTPS)", "external"),
    "gmsg":      (470, 680, 136, 50, "Google Messages web", "messages.google.com", "external"),
}

# Package nodes whose imports --check reads (node id -> the src/<name> it is).
PACKAGE_NODES = {
    "ui", "search", "send", "calendar", "cleanup", "rules", "export", "accounts",
    "settings", "ai", "secrets", "contacts", "clickup", "crypto", "messages",
    "diagnostics", "telemetry", "net_ssl", "release_notes",
}

# Ui-to-lower-layer imports leave the ui box through the gap between two row-2
# boxes, so the arrow does not pass over a box. Value = x of that gap.
GAP_X: dict[tuple[str, str], float] = {
    ("ui", "contacts"): 166, ("ui", "clickup"): 309, ("ui", "crypto"): 466,
    ("ui", "messages"): 616, ("ui", "settings"): 766, ("ui", "cache"): 916,
    ("ui", "embed"): 1066,
}

# Routes that leave a box from its side and drop through a free gap to a lane,
# (side, gap x, lane y). Used for arrows that skip a row.
SIDE_ROUTES: dict[tuple[str, str], tuple[str, float, float]] = {
    ("search", "accounts"): ("r", 158, 400),
    ("contacts", "contacts_db"): ("r", 163, 500),
    ("calendar", "calendar_db"): ("r", 459, 500),
    ("calendar", "google"): ("r", 459, 590),
    ("calendar", "caldav"): ("r", 459, 580),
    ("calendar", "ics"): ("r", 459, 570),
    ("search", "imap"): ("r", 158, 580),
    ("send", "smtp"): ("r", 316, 575),
    ("cache", "mail_cache"): ("l", 763, 500),
    ("cache", "search_index"): ("r", 913, 500),
    ("embed", "embed_index"): ("r", 1063, 500),
    ("secrets", "keychain"): ("r", 613, 575),
    ("ai", "ai_providers"): ("r", 1063, 585),
    ("clickup", "clickup_api"): ("l", 163, 665),
    ("crypto", "wkd"): ("l", 313, 665),
    ("messages", "gmsg"): ("l", 463, 665),
}

# Real import arrows (source imports target). Both directions of a cycle are listed;
# a pair in DOUBLE_HEADED is drawn once with an arrowhead at each end.
EDGES: list[tuple[str, str]] = [
    ("app", "ui"),
    ("ui", "search"), ("ui", "send"), ("ui", "calendar"), ("ui", "cleanup"),
    ("ui", "rules"), ("ui", "export"), ("ui", "ai"),
    ("ui", "contacts"), ("ui", "clickup"), ("ui", "crypto"), ("ui", "messages"),
    ("ui", "settings"), ("ui", "cache"), ("ui", "embed"),
    ("mcp", "search"), ("mcp", "calendar"),
    ("send", "search"),
    ("cleanup", "search"), ("cleanup", "settings"),
    ("ai", "rules"), ("embed", "ai"),
    ("cache", "search"),
    ("search", "accounts"), ("accounts", "search"),        # cycle, see architecture.md
    ("contacts", "accounts"), ("settings", "accounts"),
    ("messages", "diagnostics"),
    ("diagnostics", "telemetry"), ("telemetry", "diagnostics"),  # cycle
]
DOUBLE_HEADED = {frozenset({"search", "accounts"}), frozenset({"diagnostics", "telemetry"})}

# Stores and external services a package reads or writes. Each arrow is checked:
# the source file must contain the marker text. (source, target, file, marker, dashed)
DATA_EDGES: list[tuple[str, str, str, str, bool]] = [
    ("ui", "tasks", "src/ui/tasks.py", "tasks.sqlite3", False),
    ("contacts", "contacts_db", "src/contacts/store.py", "contacts.sqlite3", False),
    ("calendar", "calendar_db", "src/calendar/store.py", "calendar.db", False),
    ("cache", "mail_cache", "src/cache/mail_cache.py", "mail_cache", False),
    ("cache", "search_index", "src/cache/search_index.py", "search_index.sqlite3", False),
    ("embed", "embed_index", "src/cache/embed_index.py", "embed_index.sqlite3", False),
    ("search", "imap", "src/search/imap_client.py", "imaplib", False),
    ("send", "smtp", "src/send/smtp_client.py", "smtplib", False),
    ("calendar", "google", "src/calendar/google_calendar.py", "googleapis.com", False),
    ("calendar", "caldav", "src/calendar/caldav_client.py", "caldav", False),
    ("calendar", "ics", "src/calendar/ics_subscriptions.py", "urllib.request", False),
    ("secrets", "keychain", "src/secrets/_macos.py", "/usr/bin/security", True),
    ("ai", "ai_providers", "src/ai/client.py", "api.anthropic.com", False),
    ("clickup", "clickup_api", "src/clickup/client.py", "api.clickup.com", False),
    ("crypto", "wkd", "src/crypto/wkd.py", "/.well-known/openpgpkey", False),
    ("messages", "gmsg", "src/messages/web_client.py", "messages.google.com", False),
]

# Module name -> node id for every package node (src.<name>). src.cache and
# src.cache.embed_index are special-cased below.
_MODULE_NODE = {name: name for name in PACKAGE_NODES} | {"app": "app"}


def _node_of_module(dotted: str) -> str | None:
    """Map a dotted module name to a diagram node id, or None if not drawn."""
    parts = dotted.split(".")
    if len(parts) < 2 or parts[0] != "src":
        return None
    if parts[1] == "cache" and len(parts) > 2 and parts[2] == "embed_index":
        return "embed"
    if parts[1] == "cache":
        return "cache"
    return _MODULE_NODE.get(parts[1])


def _module_node(path: pathlib.Path) -> str | None:
    rel = path.relative_to(ROOT).with_suffix("").parts
    if rel[0] == "mcp_server":
        return "mcp"
    if rel[0] != "src":
        return None
    if len(rel) > 2 and rel[1] == "cache" and rel[2] == "embed_index":
        return "embed"
    if len(rel) > 1 and rel[1] == "app":
        return "app"
    return _node_of_module(".".join(rel))


def scan_imports() -> tuple[set[tuple[str, str]], list[str]]:
    """Return (set of (source_node, target_node) import edges, ui-import violations)."""
    edges: set[tuple[str, str]] = set()
    violations: list[str] = []
    files = list((ROOT / "src").rglob("*.py")) + list((ROOT / "mcp_server").rglob("*.py"))
    for f in files:
        if "tests" in f.parts or "__pycache__" in f.parts:
            continue
        src_node = _module_node(f)
        if src_node is None:
            continue
        tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"), filename=str(f))
        rel = str(f.relative_to(ROOT))
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            for m in mods:
                if m == "src.ui" or m.startswith("src.ui."):
                    if src_node not in ("ui", "app"):
                        violations.append(f"{rel}:{node.lineno} imports {m}")
                tgt = _node_of_module(m)
                if tgt and tgt != src_node:
                    edges.add((src_node, tgt))
    return edges, violations


def node_overlaps(nodes) -> list[str]:
    """Pairs of drawn boxes whose rectangles overlap (touching edges do not count)."""
    items = list(nodes.items())
    found: list[str] = []
    for i, (a_id, a) in enumerate(items):
        for b_id, b in items[i + 1:]:
            if (a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
                    and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]):
                found.append(f"{a_id} overlaps {b_id}")
    return found


def arrow_box_hits(routes, nodes) -> list[str]:
    """Arrows whose drawn line passes through a box other than their own source or target."""
    hits: set[str] = set()
    for s, t, pts, _cls, _dash in routes:
        for p, q in zip(pts, pts[1:]):
            for nid, n in nodes.items():
                if nid in (s, t):
                    continue
                if _segment_hits_box(p, q, n[:4]):
                    hits.add(f"{s}->{t} passes over {nid}")
    return sorted(hits)


def check() -> bool:
    actual, violations = scan_imports()
    ok = True
    for s, t in EDGES:
        if (s, t) in actual:
            print(f"  ok    {s} -> {t}")
        else:
            print(f"  MISSING {s} -> {t}  (no such import in code)")
            ok = False
    for s, t, rel, marker, _dashed in DATA_EDGES:
        text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        if marker in text:
            print(f"  ok    {s} -> {t}  ({rel} contains {marker!r})")
        else:
            print(f"  MISSING {s} -> {t}  ({rel} has no {marker!r})")
            ok = False
    overlaps = node_overlaps(NODES)
    if overlaps:
        ok = False
        print("  FAIL  boxes overlap:")
        for o in overlaps:
            print("   ", o)
    else:
        print("  ok    no two boxes overlap")
    hits = arrow_box_hits(_routes(), NODES)
    if hits:
        ok = False
        print("  FAIL  arrow passes over a box:")
        for h in hits:
            print("   ", h)
    else:
        print("  ok    no arrow passes over a box")
    conflicts = arrow_conflicts(_routes())
    if conflicts:
        print(f"  note  {len(conflicts)} pair(s) of unrelated arrows cross or overlap (layout"
              " warning, not failed by --check; see docs/architecture.md):")
        for c in conflicts:
            print("   ", c)
    else:
        print("  ok    no unrelated arrows cross or overlap")
    if violations:
        ok = False
        print("  BACKEND IMPORTS src.ui:")
        for v in violations:
            print("   ", v)
    else:
        print("  ok    no module outside src/ui and src/app.py imports src.ui")
    undrawn = sorted(_undrawn(actual))
    print(f"  note  {len(undrawn)} real import edge(s) between drawn packages are not drawn"
          " (run --audit; limit documented in docs/architecture.md)")
    return ok


def _undrawn(actual: set[tuple[str, str]]) -> set[tuple[str, str]]:
    drawn = set(EDGES)
    return {(s, t) for s, t in actual
            if s in PACKAGE_NODES | {"app", "mcp", "embed", "cache"}
            and t in NODES and (s, t) not in drawn and s in NODES and t in NODES}


def audit() -> int:
    actual, _ = scan_imports()
    undrawn = sorted(_undrawn(actual))
    for s, t in undrawn:
        print(f"  undrawn {s} -> {t}")
    print(f"{len(undrawn)} undrawn real import edge(s) between drawn nodes")
    return 0


# ---------------------------------------------------------------- SVG output

PALETTE = {
    "entry":    ("#eef2f7", "#5b6b82"),
    "ui":       ("#dbeafe", "#1d4ed8"),
    "backend":  ("#ecfdf5", "#047857"),
    "cache":    ("#fef3c7", "#b45309"),
    "ai":       ("#f3e8ff", "#7e22ce"),
    "store":    ("#f1f5f9", "#334155"),
    "external": ("#fee2e2", "#b91c1c"),
}


def _route(s: str, t: str, lane_count: collections.Counter) -> list[tuple[float, float]]:
    """Orthogonal polyline from node s to node t (arrowhead at t)."""
    a, b = NODES[s], NODES[t]
    acx, bcx = a[0] + a[2] / 2, b[0] + b[2] / 2
    if a[1] == b[1]:  # same row
        lo, hi = sorted((a[0], b[0]))
        between = [n for nid, n in NODES.items()
                   if n[1] == a[1] and nid not in (s, t) and lo < n[0] < hi]
        cy = a[1] + a[3] / 2
        if not between:
            if b[0] > a[0]:
                return [(a[0] + a[2], cy), (b[0], cy)]
            return [(a[0], cy), (b[0] + b[2], cy)]
        sx = min(max(bcx, a[0] + 12), a[0] + a[2] - 12)
        ex = min(max(acx, b[0] + 12), b[0] + b[2] - 12)
        if a[1] < 300:  # row 2: lanes above the row
            key = ("top", a[1])
            lane = a[1] - 10 - 6 * lane_count[key]
        else:  # row 4: lanes below the row
            key = ("bot", a[1])
            lane = a[1] + a[3] + 10 + 6 * lane_count[key]
        lane_count[key] += 1
        top = a[1] if lane < a[1] else a[1] + a[3]
        return [(sx, top), (sx, lane), (ex, lane), (ex, top)]
    # vertical: find the band between the two rows
    down = b[1] > a[1]
    top_t = b[1] if down else a[1]
    band = max((n[1] + n[3] for n in NODES.values() if n[1] + n[3] <= top_t - 1), default=0)
    if down:
        start_y, end_y = a[1] + a[3], b[1]
    else:
        start_y, end_y = a[1], b[1] + b[3]
    if (s, t) in GAP_X:
        sx, ex = GAP_X[(s, t)], bcx
    else:
        sx = min(max(bcx, a[0] + 12), a[0] + a[2] - 12)
        ex = min(max(sx, b[0] + 12), b[0] + b[2] - 12)
    if abs(sx - ex) < 0.5:
        return [(sx, start_y), (ex, end_y)]
    key = ("band", band)
    lane = band + 10 + 6 * lane_count[key]
    lane_count[key] += 1
    return [(sx, start_y), (sx, lane), (ex, lane), (ex, end_y)]


def _any_route(s: str, t: str, lane_count: collections.Counter) -> list[tuple[float, float]]:
    """Side route when one is declared for (s, t), otherwise the automatic router."""
    if (s, t) in SIDE_ROUTES:
        side, gx, lane = SIDE_ROUTES[(s, t)]
        return _side_route(s, t, side, gx, lane)
    return _route(s, t, lane_count)


def _side_route(s: str, t: str, side: str, gx: float, lane: float) -> list[tuple[float, float]]:
    """Leave s from its left or right side, drop through gap gx to lane, enter t."""
    a, b = NODES[s], NODES[t]
    sy = a[1] + a[3] / 2
    sx = a[0] + a[2] if side == "r" else a[0]
    tx = b[0] + b[2] / 2
    ty = b[1] if b[1] > a[1] else b[1] + b[3]
    return [(sx, sy), (gx, sy), (gx, lane), (tx, lane), (tx, ty)]


def _segment_hits_box(p, q, box, pad=2.0) -> bool:
    x, y, w, h = box
    x0, y0, x1, y1 = x + pad, y + pad, x + w - pad, y + h - pad
    for i in range(1, 60):  # sample interior points
        t = i / 60
        px = p[0] + (q[0] - p[0]) * t
        py = p[1] + (q[1] - p[1]) * t
        if x0 < px < x1 and y0 < py < y1:
            return True
    return False


def _routes() -> list[tuple[str, str, list[tuple[float, float]], str, str]]:
    """Every drawn arrow as (source, target, polyline, css class, dash pattern)."""
    routes: list[tuple[str, str, list[tuple[float, float]], str, str]] = []
    lane_count: collections.Counter = collections.Counter()
    seen_double: set[frozenset] = set()
    for s, t in EDGES:
        pair = frozenset({s, t})
        if pair in DOUBLE_HEADED:
            if pair in seen_double:
                continue  # drawn once, with a head at each end
            seen_double.add(pair)
            cls = "e2"
        else:
            cls = "e"
        routes.append((s, t, _any_route(s, t, lane_count), cls, ""))
    for s, t, _rel, _marker, dashed in DATA_EDGES:
        routes.append((s, t, _any_route(s, t, lane_count), "e", "4 3" if dashed else ""))
    return routes


_TOL = 0.5


def _seg_conflict(p, q, r, t) -> str | None:
    """Conflict between axis-aligned segments pq and rt: 'overlaps', 'crosses' or None.
    Touching at an endpoint is not a conflict (an arrow turning at another's corner)."""
    p_h = abs(p[1] - q[1]) < _TOL
    r_h = abs(r[1] - t[1]) < _TOL
    if p_h == r_h:  # parallel: same line and shared run of length > tolerance
        c1 = p[1] if p_h else p[0]
        c2 = r[1] if r_h else r[0]
        if abs(c1 - c2) >= _TOL:
            return None
        a0, a1 = sorted((p[0], q[0]) if p_h else (p[1], q[1]))
        b0, b1 = sorted((r[0], t[0]) if r_h else (r[1], t[1]))
        return "overlaps" if min(a1, b1) - max(a0, b0) > _TOL else None
    h, v = ((p, q), (r, t)) if p_h else ((r, t), (p, q))  # h horizontal, v vertical
    hy = h[0][1]
    hx0, hx1 = sorted((h[0][0], h[1][0]))
    vx = v[0][0]
    vy0, vy1 = sorted((v[0][1], v[1][1]))
    if hx0 + _TOL < vx < hx1 - _TOL and vy0 + _TOL < hy < vy1 - _TOL:
        return "crosses"
    return None


def arrow_conflicts(routes) -> list[str]:
    """Pairs of drawn arrows whose segments cross or run along each other. Arrows that share
    a node are exempt: a fan-out or fan-in is drawn as a shared trunk on purpose."""
    segs = [(i, s, t, a, b) for i, (s, t, pts, _c, _d) in enumerate(routes)
            for a, b in zip(pts, pts[1:])]
    found: list[str] = []
    for x in range(len(segs)):
        for y in range(x + 1, len(segs)):
            i, s1, t1, a, b = segs[x]
            j, s2, t2, c, d = segs[y]
            if i == j or {s1, t1} & {s2, t2}:
                continue
            kind = _seg_conflict(a, b, c, d)
            if kind:
                found.append(f"{s1}->{t1} {kind} {s2}->{t2} near ({b[0]:.0f},{b[1]:.0f})")
    return found


def render() -> str:
    out: list[str] = []
    W, H = 1300, 800
    out.append(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
               'role="img" aria-labelledby="t d">')
    out.append('<title id="t">Bravamail architecture</title>')
    out.append('<desc id="d">Import arrows between the Bravamail UI and backend packages, '
               'the SQLite stores they read or write, and the external services they connect '
               'to (Google, CalDAV, ICS, IMAP, SMTP, macOS Keychain, AI providers, ClickUp API, '
               'WKD key servers, Google Messages web). Generated from '
               'docs/architecture.py, which checks each drawn arrow against the code.</desc>')
    out.append('<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" '
               'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
               '<path d="M0,0 L10,5 L0,10 z" fill="#475569"/></marker></defs>')
    out.append('<style>text{font-family:-apple-system,Helvetica,Arial,sans-serif}'
               '.t{font-size:14px;font-weight:600;fill:#0f172a}'
               '.s{font-size:11px;fill:#475569}'
               '.e{stroke:#475569;stroke-width:1.4;fill:none;marker-end:url(#arr)}'
               '.e2{stroke:#475569;stroke-width:1.4;fill:none;marker-start:url(#arr);marker-end:url(#arr)}'
               '.lbl{font-size:10px;fill:#64748b}'
               '@media (prefers-color-scheme: dark){.t{fill:#e2e8f0}.s{fill:#94a3b8}'
               '.e,.e2{stroke:#94a3b8}.lbl{fill:#94a3b8}}</style>')
    out.append(f'<rect width="{W}" height="{H}" fill="none"/>')

    routes = _routes()
    for s, t, pts, cls, dash in routes:
        d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(f'<path class="{cls}" d="{d}"{dash_attr}/>')

    for nid, (x, y, w, h, title, sub, kind) in NODES.items():
        fill, stroke = PALETTE[kind]
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" '
                   f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
        out.append(f'<text class="t" x="{x + w / 2}" y="{y + h / 2 - 3}" text-anchor="middle">'
                   f'{escape(title)}</text>')
        out.append(f'<text class="s" x="{x + w / 2}" y="{y + h / 2 + 13}" text-anchor="middle">'
                   f'{escape(sub)}</text>')

    out.append(f'<text class="lbl" x="20" y="{H - 34}">Solid arrow = Python import (A imports B) '
               f'or a package reading or writing a store or service. Dashed = subprocess call. '
               f'Backend never imports src/ui.</text>')
    out.append(f'<text class="lbl" x="20" y="{H - 14}">Source: docs/architecture.py. '
               f'Arrows are checked against the code by --check (BRAV-98).</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    if "--audit" in argv:
        return audit()
    ok = check()
    if "--check" in argv:
        print("ARCHITECTURE CHECK " + ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    if not ok:
        print("ARCHITECTURE CHECK FAIL - not writing SVG")
        return 1
    OUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
