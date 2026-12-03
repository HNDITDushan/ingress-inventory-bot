"""
Agent stats and goals.

Ingress Prime's "Copy stats" gives two lines: a header row and a value row,
separated by tabs. Each paste is saved as a snapshot. Goals compare snapshots
to see how much a stat grew this day / week / month / year, or (for lifetime
goals) how close the stat is to a target total.

Nothing in here talks to Telegram, so it can be tested on its own.
"""

import json
import math
import re
from datetime import datetime, timedelta

TEXT_FIELDS = ["Time Span", "Agent Name", "Agent Faction", "Date (yyyy-mm-dd)", "Time (hh:mm:ss)"]

STAT_FIELDS = [
    "Level", "Lifetime AP", "Current AP", "Unique Portals Visited", "Unique Portals Drone Visited",
    "Furthest Drone Distance", "Seer Points", "XM Collected", "OPR Agreements",
    "Portal Scans Uploaded", "Uniques Scout Controlled", "Resonators Deployed", "Links Created",
    "Control Fields Created", "Mind Units Captured", "Longest Link Ever Created",
    "Largest Control Field", "XM Recharged", "Portals Captured", "Unique Portals Captured",
    "Mods Deployed", "Hacks", "Drone Hacks", "Glyph Hack Points", "Completed Hackstreaks",
    "Longest Sojourner Streak", "Resonators Destroyed", "Portals Neutralized",
    "Enemy Links Destroyed", "Enemy Fields Destroyed", "Battle Beacon Combatant",
    "Drones Returned", "Machina Links Destroyed", "Machina Resonators Destroyed",
    "Machina Portals Neutralized", "Machina Portals Reclaimed", "Max Time Portal Held",
    "Max Time Link Maintained", "Max Link Length x Days", "Max Time Field Held",
    "Largest Field MUs x Days", "Forced Drone Recalls", "Distance Walked",
    "Kinetic Capsules Completed", "Unique Missions Completed", "Research Bounties Completed",
    "Research Days Completed", "First Saturday Events", "Second Sunday Events", "OPR Live Events",
    "Orion Tokens", "Orion Link And Field Points", "Apollo Tokens", "Apollo Mod Battle Points",
    "Cygnus Tokens", "Cygnus Battle Beacons", "Recursions", "Months Subscribed",
    # Added later; kept at the end so the numbers in older buttons still point at the same stat.
    "Cygnus Reso Points",
]
STAT_INDEX = {name: i for i, name in enumerate(STAT_FIELDS)}
KNOWN_HEADERS = sorted(TEXT_FIELDS + STAT_FIELDS, key=len, reverse=True)

# Shown first when picking a stat for a goal, and on the stats summary.
POPULAR_STATS = [
    "Lifetime AP", "Unique Portals Visited", "Unique Portals Captured", "Hacks",
    "Glyph Hack Points", "Resonators Deployed", "Links Created", "Control Fields Created",
    "Mind Units Captured", "Distance Walked", "Portals Captured", "Mods Deployed",
    "Resonators Destroyed", "XM Recharged", "Drone Hacks", "Unique Missions Completed",
]
PICK_ORDER = POPULAR_STATS + [s for s in STAT_FIELDS if s not in POPULAR_STATS]

STAT_UNITS = {
    "Distance Walked": "km", "Longest Link Ever Created": "km", "Furthest Drone Distance": "km",
    "Max Time Portal Held": "days", "Max Time Link Maintained": "days",
    "Max Time Field Held": "days", "Months Subscribed": "months",
}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Short names and badge names people actually use.
STAT_ALIASES = {
    "ap": "Lifetime AP", "uv": "Unique Portals Visited", "upv": "Unique Portals Visited",
    "uniques": "Unique Portals Visited", "explorer": "Unique Portals Visited",
    "uc": "Unique Portals Captured", "upc": "Unique Portals Captured",
    "pioneer": "Unique Portals Captured", "mu": "Mind Units Captured",
    "mus": "Mind Units Captured", "illuminator": "Mind Units Captured",
    "fields": "Control Fields Created", "mindcontroller": "Control Fields Created",
    "links": "Links Created", "connector": "Links Created", "res": "Resonators Deployed",
    "builder": "Resonators Deployed", "purifier": "Resonators Destroyed",
    "hacker": "Hacks", "glyph": "Glyph Hack Points", "glyphs": "Glyph Hack Points",
    "translator": "Glyph Hack Points", "walk": "Distance Walked", "km": "Distance Walked",
    "trekker": "Distance Walked", "xm": "XM Collected", "recharger": "XM Recharged",
    "liberator": "Portals Captured", "engineer": "Mods Deployed", "seer": "Seer Points",
    "missions": "Unique Missions Completed", "specops": "Unique Missions Completed",
    "maverick": "Drone Hacks", "sojourner": "Longest Sojourner Streak",
}


def lookup_stat(raw: str, available):
    """Match typed text like 'hacks', 'UPV' or 'explorer' to a stat name."""
    key = _norm(raw)
    if not key:
        return None
    available = list(available)
    alias = STAT_ALIASES.get(key)
    if alias in available:
        return alias
    for name in available:
        if _norm(name) == key:
            return name
    partial = [name for name in available if key in _norm(name)]
    return partial[0] if len(partial) == 1 else None


# ---------------------------------------------------------------------------
# Parsing the pasted stats
# ---------------------------------------------------------------------------

class StatsError(Exception):
    """The pasted text isn't usable stats; the message says why."""


def looks_like_stats(text: str) -> bool:
    return text.lstrip().lower().startswith("time span")


def _cells(line: str):
    cells = [c.strip() for c in line.split("\t")]
    while cells and not cells[-1]:
        cells.pop()
    return cells


def _match_headers(line: str):
    """Split a header row whose tabs became spaces, using the known stat names.

    Words that don't start a known name (a stat Ingress added after this was
    written) are kept together as one unknown name, up to the next known one.
    """
    words = line.split()
    headers, unknown, i = [], [], 0
    while i < len(words):
        rest = " ".join(words[i:])
        for name in KNOWN_HEADERS:
            if rest == name or rest.startswith(name + " "):
                if unknown:
                    headers.append(" ".join(unknown))
                    unknown = []
                headers.append(name)
                i += len(name.split())
                break
        else:
            unknown.append(words[i])
            i += 1
    if unknown:
        headers.append(" ".join(unknown))
    if not any(h in TEXT_FIELDS for h in headers) or sum(h in STAT_INDEX for h in headers) < 5:
        return None
    return headers


def parse_stats(text: str) -> dict:
    """Returns {"agent", "faction", "taken_at", "values"}; raises StatsError."""
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        raise StatsError("I need both lines: the header row and the row of numbers under it.")
    header_line, value_line = lines[0], lines[1]

    if "\t" in header_line and "\t" in value_line:
        headers, values = _cells(header_line), _cells(value_line)
    else:
        headers = _match_headers(header_line)
        if headers is None:
            raise StatsError(
                "I couldn't read the stat names. Please paste the stats exactly as Ingress copies them."
            )
        values = value_line.split()
        if values[:2] == ["ALL", "TIME"]:
            values = ["ALL TIME"] + values[2:]
        if len(values) > len(headers):
            # Two new stat names side by side got read as one, so the numbers would shift.
            raise StatsError(
                "Ingress has stat names I don't know yet, so I can't line the numbers up. "
                "Please tell the bot owner."
            )
    if len(values) < len(headers):
        raise StatsError("Some numbers are missing. Please copy the stats again and paste all of it.")

    row = dict(zip(headers, values))
    span = row.get("Time Span", "").upper()
    if span != "ALL TIME":
        raise StatsError(
            f"Those are <b>{span or 'unknown'}</b> stats. In Ingress pick <b>ALL TIME</b> before copying."
        )
    agent = row.get("Agent Name", "").strip()
    if not agent:
        raise StatsError("I couldn't find the agent name in that.")
    try:
        taken_at = datetime.strptime(
            f"{row.get('Date (yyyy-mm-dd)', '')} {row.get('Time (hh:mm:ss)', '')}", "%Y-%m-%d %H:%M:%S"
        )
    except ValueError:
        raise StatsError("I couldn't read the date and time in that.") from None

    numbers = {}
    for header in headers:
        if header in TEXT_FIELDS:
            continue
        value = row[header].replace(",", "")
        if re.fullmatch(r"-?\d+", value):
            numbers[header] = int(value)
    if not numbers:
        raise StatsError("I couldn't find any numbers in that.")
    return {"agent": agent, "faction": row.get("Agent Faction", ""), "taken_at": taken_at, "values": numbers}


AMOUNT_RE = re.compile(r"^(\d+(?:\.\d+)?)([kmb]?)$", re.IGNORECASE)
AMOUNT_SCALE = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def parse_amount(text: str):
    """'1500', '1,500', '1.5k', '2M' -> int, or None."""
    m = AMOUNT_RE.match(re.sub(r"[\s,_]", "", text))
    if not m:
        return None
    amount = round(float(m[1]) * AMOUNT_SCALE[m[2].lower()])
    return amount if amount > 0 else None


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

TS_FORMAT = "%Y-%m-%d %H:%M:%S"


def _ts(dt: datetime) -> str:
    return dt.strftime(TS_FORMAT)


def init_stats_db(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            faction TEXT NOT NULL DEFAULT '',
            UNIQUE(owner_id, name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stat_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            taken_at TEXT NOT NULL,
            saved_at TEXT NOT NULL,
            data TEXT NOT NULL,
            UNIQUE(agent_id, taken_at)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            stat TEXT NOT NULL,
            period TEXT NOT NULL,
            target INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(agent_id, stat, period)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS goal_alerts (
            goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
            period_key TEXT NOT NULL,
            kind TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            PRIMARY KEY (goal_id, period_key, kind)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS grid_keys (
            owner_id INTEGER PRIMARY KEY,
            api_key TEXT NOT NULL,
            agent_name TEXT NOT NULL,
            added_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS grid_org_keys (
            owner_id INTEGER PRIMARY KEY,
            api_key TEXT NOT NULL,
            agent_name TEXT NOT NULL,
            added_at TEXT NOT NULL
        )
        """
    )
    agent_columns = {row["name"] for row in conn.execute("PRAGMA table_info(agents)")}
    if "started_on" not in agent_columns:
        # The day the agent started playing (YYYY-MM-DD), for lifetime averages.
        conn.execute("ALTER TABLE agents ADD COLUMN started_on TEXT")
    if "other_medals" not in agent_columns:
        # Profile medals that stats can't show (events, anniversaries…), so the
        # total keeps up by itself as stat medals are earned.
        conn.execute("ALTER TABLE agents ADD COLUMN other_medals INTEGER")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(goals)")}
    if "note" not in columns:
        conn.execute("ALTER TABLE goals ADD COLUMN note TEXT NOT NULL DEFAULT ''")
    if "start_value" not in columns:
        # Lifetime goals measure progress from the value when they were set.
        conn.execute("ALTER TABLE goals ADD COLUMN start_value INTEGER")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS leaderboards (
            agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
            stat TEXT NOT NULL,
            entries TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (agent_id, stat)
        )
        """
    )


def _snapshot(row):
    if row is None:
        return None
    return {"taken_at": datetime.strptime(row["taken_at"], TS_FORMAT), "values": json.loads(row["data"])}


def list_agents(conn, owner_id: int):
    """The owner's agents, most recently updated first."""
    return conn.execute(
        """
        SELECT a.*, MAX(s.taken_at) AS last_taken
        FROM agents a LEFT JOIN stat_snapshots s ON s.agent_id = a.id
        WHERE a.owner_id = ?
        GROUP BY a.id
        ORDER BY last_taken DESC, a.name COLLATE NOCASE
        """,
        (owner_id,),
    ).fetchall()


def get_agent(conn, owner_id: int, agent_id: int):
    return conn.execute(
        "SELECT * FROM agents WHERE id = ? AND owner_id = ?", (agent_id, owner_id)
    ).fetchone()


def latest_snapshot(conn, agent_id: int, before: datetime = None):
    if before is None:
        row = conn.execute(
            "SELECT * FROM stat_snapshots WHERE agent_id = ? ORDER BY taken_at DESC LIMIT 1",
            (agent_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM stat_snapshots WHERE agent_id = ? AND taken_at < ? "
            "ORDER BY taken_at DESC LIMIT 1",
            (agent_id, _ts(before)),
        ).fetchone()
    return _snapshot(row)


def _first_snapshot_between(conn, agent_id: int, start: datetime, end: datetime):
    row = conn.execute(
        "SELECT * FROM stat_snapshots WHERE agent_id = ? AND taken_at >= ? AND taken_at < ? "
        "ORDER BY taken_at LIMIT 1",
        (agent_id, _ts(start), _ts(end)),
    ).fetchone()
    return _snapshot(row)


def save_snapshot(conn, owner_id: int, parsed: dict, now: datetime):
    """Store a parsed paste. Returns (agent, previous latest snapshot, is_new)."""
    conn.execute(
        "INSERT INTO agents (owner_id, name, faction) VALUES (?, ?, ?) "
        "ON CONFLICT(owner_id, name) DO UPDATE SET faction = excluded.faction",
        (owner_id, parsed["agent"], parsed["faction"]),
    )
    agent = conn.execute(
        "SELECT * FROM agents WHERE owner_id = ? AND name = ?", (owner_id, parsed["agent"])
    ).fetchone()
    previous = latest_snapshot(conn, agent["id"])
    cur = conn.execute(
        "INSERT OR IGNORE INTO stat_snapshots (agent_id, taken_at, saved_at, data) VALUES (?, ?, ?, ?)",
        (agent["id"], _ts(parsed["taken_at"]), _ts(now), json.dumps(parsed["values"])),
    )
    return agent, previous, cur.rowcount == 1


DUPLICATE_MINUTES = 15


def _near_duplicate(conn, agent_id: int, snap) -> bool:
    """Is the same upload already saved? (Same Lifetime AP within a few minutes.)

    the-grid.org stamps uploads with the upload time, which can differ from the
    paste's own time by seconds or minutes.
    """
    ap = snap["values"].get("Lifetime AP")
    if ap is None:
        return False
    window = timedelta(minutes=DUPLICATE_MINUTES)
    return conn.execute(
        "SELECT 1 FROM stat_snapshots WHERE agent_id = ? AND taken_at BETWEEN ? AND ? "
        "AND json_extract(data, '$.\"Lifetime AP\"') = ? LIMIT 1",
        (agent_id, _ts(snap["taken_at"] - window), _ts(snap["taken_at"] + window), ap),
    ).fetchone() is not None


def import_snapshots(conn, owner_id: int, agent_name: str, snapshots, now: datetime):
    """Store many snapshots (e.g. from the-grid). Returns (agent, previous latest, added).

    Snapshots already stored (same time, or same Lifetime AP a few minutes
    apart) are skipped. Missing Level is taken from the snapshot before. The agent's faction
    is left as it is (the-grid's upload list doesn't include it).
    """
    agent = conn.execute(
        "SELECT * FROM agents WHERE owner_id = ? AND name = ? COLLATE NOCASE", (owner_id, agent_name)
    ).fetchone()
    if agent is None:
        conn.execute("INSERT INTO agents (owner_id, name) VALUES (?, ?)", (owner_id, agent_name))
        agent = conn.execute(
            "SELECT * FROM agents WHERE owner_id = ? AND name = ?", (owner_id, agent_name)
        ).fetchone()
    previous = latest_snapshot(conn, agent["id"])
    added = 0
    for snap in snapshots:
        if _near_duplicate(conn, agent["id"], snap):
            continue
        if "Level" not in snap["values"]:
            before = conn.execute(
                "SELECT data FROM stat_snapshots WHERE agent_id = ? AND taken_at < ? "
                "AND json_extract(data, '$.Level') IS NOT NULL ORDER BY taken_at DESC LIMIT 1",
                (agent["id"], _ts(snap["taken_at"])),
            ).fetchone()
            if before:
                snap = {**snap, "values": {"Level": json.loads(before["data"])["Level"], **snap["values"]}}
        cur = conn.execute(
            "INSERT OR IGNORE INTO stat_snapshots (agent_id, taken_at, saved_at, data) VALUES (?, ?, ?, ?)",
            (agent["id"], _ts(snap["taken_at"]), _ts(now), json.dumps(snap["values"])),
        )
        added += cur.rowcount
    return agent, previous, added


# the-grid.blue keys live in grid_keys, the old the-grid.org keys in grid_org_keys.
_KEY_TABLES = {"blue": "grid_keys", "org": "grid_org_keys"}


def get_grid_key(conn, owner_id: int, source: str = "blue"):
    return conn.execute(f"SELECT * FROM {_KEY_TABLES[source]} WHERE owner_id = ?", (owner_id,)).fetchone()


def set_grid_key(conn, owner_id: int, api_key: str, agent_name: str, now: datetime, source: str = "blue"):
    conn.execute(
        f"INSERT INTO {_KEY_TABLES[source]} (owner_id, api_key, agent_name, added_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(owner_id) DO UPDATE SET api_key = excluded.api_key, "
        "agent_name = excluded.agent_name, added_at = excluded.added_at",
        (owner_id, api_key, agent_name, _ts(now)),
    )


def delete_grid_key(conn, owner_id: int, source: str = "blue"):
    conn.execute(f"DELETE FROM {_KEY_TABLES[source]} WHERE owner_id = ?", (owner_id,))


def stat_choices(snapshot):
    """Stats that can be picked for a goal, popular ones first."""
    values = snapshot["values"] if snapshot else {}
    known = [s for s in PICK_ORDER if s in values]
    return known + sorted(s for s in values if s not in STAT_INDEX)


# ---------------------------------------------------------------------------
# Goals
# ---------------------------------------------------------------------------

PERIODS = ["daily", "weekly", "monthly", "yearly", "lifetime"]
PERIOD_LABEL = {
    "daily": "Daily", "weekly": "Weekly", "monthly": "Monthly", "yearly": "Yearly", "lifetime": "Lifetime",
}
PERIOD_EMOJI = {"daily": "☀️", "weekly": "📅", "monthly": "🗓", "yearly": "🎆", "lifetime": "🏔"}
PERIOD_NOUN = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}

# Remind about an unfinished goal once this little time is left in its period.
REMIND_BEFORE = {
    "daily": timedelta(hours=3),
    "weekly": timedelta(days=1),
    "monthly": timedelta(days=3),
    "yearly": timedelta(days=14),
}
NEAR_PCT = 80


def period_window(period: str, now: datetime):
    """(start, end, key) of the period containing now; start/end are None for lifetime."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "daily":
        return day, day + timedelta(days=1), day.strftime("%Y-%m-%d")
    if period == "weekly":
        start = day - timedelta(days=day.weekday())
        year, week, _ = start.isocalendar()
        return start, start + timedelta(days=7), f"{year}-W{week:02d}"
    if period == "monthly":
        start = day.replace(day=1)
        return start, (start + timedelta(days=32)).replace(day=1), start.strftime("%Y-%m")
    if period == "yearly":
        start = day.replace(month=1, day=1)
        return start, start.replace(year=start.year + 1), str(start.year)
    return None, None, "lifetime"


def previous_window(period: str, now: datetime):
    start, _, _ = period_window(period, now)
    return period_window(period, start - timedelta(seconds=1))


def gain_between(conn, agent_id: int, stat: str, start: datetime, end: datetime):
    """How much stat grew in [start, end), or None without a snapshot in that range.

    The baseline is the last snapshot before start; without one, the first
    snapshot inside the range is used (so growth before it isn't counted).
    """
    last = latest_snapshot(conn, agent_id, before=end)
    if last is None or last["taken_at"] < start or stat not in last["values"]:
        return None
    base = latest_snapshot(conn, agent_id, before=start)
    if base is None or stat not in base["values"]:
        base = _first_snapshot_between(conn, agent_id, start, end)
    gain = last["values"][stat] - base["values"].get(stat, last["values"][stat])
    return {
        "gain": max(0, gain),
        "base_at": base["taken_at"],
        "last_at": last["taken_at"],
        # False when only one snapshot was available, so nothing could be compared.
        "measured": base["taken_at"] < last["taken_at"],
    }


INGRESS_LAUNCH = datetime(2012, 11, 15)


def parse_start_date(text: str):
    """'2017-03-01', '2017/3/1', '01.03.2017' or '2017-03' -> datetime, or None."""
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y", "%d/%m/%Y", "%Y-%m", "%Y/%m"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def set_start_date(conn, agent_id: int, day: datetime):
    conn.execute("UPDATE agents SET started_on = ? WHERE id = ?", (day.strftime("%Y-%m-%d"), agent_id))


def stat_daily_rate(conn, agent, stat: str):
    """(per day, since, basis) for one stat, or None.

    With the agent's start date set: the latest value over the whole career
    ("career"). Otherwise the growth between the first and latest pastes that
    have the stat, if they are at least a day apart ("tracked").
    """
    latest = latest_snapshot(conn, agent["id"])
    total = latest["values"].get(stat) if latest else None
    if not total:
        return None
    started = agent["started_on"] if "started_on" in agent.keys() else None
    if started:
        since = datetime.strptime(started, "%Y-%m-%d")
        days = max(1.0, (latest["taken_at"] - since).total_seconds() / 86400)
        return total / days, since, "career"
    for row in conn.execute(
        "SELECT * FROM stat_snapshots WHERE agent_id = ? ORDER BY taken_at", (agent["id"],)
    ):
        first = _snapshot(row)
        if stat in first["values"]:
            break
    else:
        return None
    days = (latest["taken_at"] - first["taken_at"]).total_seconds() / 86400
    if days < 1:
        return None
    return (total - first["values"][stat]) / days, first["taken_at"], "tracked"


def ap_report(conn, agent, now: datetime):
    return stat_report(conn, agent, "Lifetime AP", now)


def load_history(conn, agent_id: int):
    """[(taken_at text, values)] oldest first — read once, shared by many stat reports."""
    return [(row["taken_at"], json.loads(row["data"])) for row in conn.execute(
        "SELECT taken_at, data FROM stat_snapshots WHERE agent_id = ? ORDER BY taken_at", (agent_id,))]


def stat_report(conn, agent, stat: str, now: datetime, history=None):
    """How much one stat grew today / this week / this month, its averages and best periods.

    Averages use the agent's start date when set (whole career); otherwise
    the growth between the first and latest saved stats.
    """
    report = {}
    for period in ("daily", "weekly", "monthly", "yearly"):
        start, end, _ = period_window(period, now)
        report[period] = gain_between(conn, agent["id"], stat, start, end)

    rate = stat_daily_rate(conn, agent, stat)
    per_day, since, basis = rate if rate else (None, None, None)
    report["avg"] = None if per_day is None else {
        "day": round(per_day), "month": round(per_day * 30.44), "year": round(per_day * 365.25),
        "day_exact": per_day,
        "since": since, "basis": basis,
    }
    report["best"] = best_periods(conn, agent["id"], stat, history)
    return report


def _prev_period(key: str, kind: str) -> str:
    if kind == "day":
        return (datetime.strptime(key, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    if kind == "month":
        y, m = map(int, key.split("-"))
        return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"
    return str(int(key) - 1)


def best_ap_periods(conn, agent_id: int):
    return best_periods(conn, agent_id, "Lifetime AP")


def best_periods(conn, agent_id: int, stat: str, history=None):
    """{"day"|"month"|"year": {"key", "gain", "partial"}} — the period where stat grew most.

    A period's gain is its last saved value minus the last value of the period
    before; with nothing saved in the period before, the period's own first
    value is used and "partial" is True (growth before your first stats isn't counted).
    """
    if history is None:
        history = load_history(conn, agent_id)
    pastes = [(taken_at, values[stat]) for taken_at, values in history if stat in values]
    out = {}
    for kind, width in (("day", 10), ("month", 7), ("year", 4)):
        periods = {}
        for taken_at, ap in pastes:
            key = taken_at[:width]
            first, _last = periods.get(key, (ap, ap))
            periods[key] = (first, ap)
        best = None
        for key, (first, last) in periods.items():
            prev = _prev_period(key, kind)
            partial = prev not in periods
            gain = last - (first if partial else periods[prev][1])
            if gain > 0 and (best is None or gain > best["gain"]):
                best = {"key": key, "gain": gain, "partial": partial}
        if best:
            out[kind] = best
    return out


# ---------------------------------------------------------------------------
# Levels and medals (from the Ingress Wiki)
# ---------------------------------------------------------------------------

TIERS = ["Bronze", "Silver", "Gold", "Platinum", "Onyx"]

# level: (AP needed, [(tier, how many medals of that tier or better)])
LEVELS = {
    1: (0, []), 2: (2_500, []), 3: (20_000, []), 4: (70_000, []), 5: (150_000, []),
    6: (300_000, []), 7: (600_000, []), 8: (1_200_000, []),
    9: (2_400_000, [("Gold", 1), ("Silver", 4)]),
    10: (4_000_000, [("Gold", 2), ("Silver", 5)]),
    11: (6_000_000, [("Gold", 4), ("Silver", 6)]),
    12: (8_400_000, [("Gold", 6), ("Silver", 7)]),
    13: (12_000_000, [("Platinum", 1), ("Gold", 7)]),
    14: (17_000_000, [("Platinum", 2)]),
    15: (24_000_000, [("Platinum", 3)]),
    16: (40_000_000, [("Onyx", 2), ("Platinum", 4)]),
}

# Medals that can be read from the stats paste: (medal, stat, tier thresholds).
MEDAL_STATS = [
    ("Explorer", "Unique Portals Visited", [100, 1_000, 2_000, 10_000, 30_000]),
    ("Pioneer", "Unique Portals Captured", [20, 200, 1_000, 5_000, 20_000]),
    ("Liberator", "Portals Captured", [100, 1_000, 5_000, 15_000, 40_000]),
    ("Builder", "Resonators Deployed", [2_000, 10_000, 30_000, 100_000, 200_000]),
    ("Connector", "Links Created", [50, 1_000, 5_000, 25_000, 100_000]),
    ("Mind Controller", "Control Fields Created", [100, 500, 2_000, 10_000, 40_000]),
    ("Illuminator", "Mind Units Captured", [2_000, 50_000, 250_000, 1_000_000, 4_000_000]),
    ("Recharger", "XM Recharged", [100_000, 1_000_000, 3_000_000, 10_000_000, 25_000_000]),
    ("Hacker", "Hacks", [2_000, 10_000, 30_000, 100_000, 200_000]),
    ("Translator", "Glyph Hack Points", [200, 2_000, 6_000, 20_000, 50_000]),
    ("Purifier", "Resonators Destroyed", [2_000, 10_000, 30_000, 100_000, 300_000]),
    ("Engineer", "Mods Deployed", [150, 1_500, 5_000, 20_000, 50_000]),
    ("Trekker", "Distance Walked", [10, 100, 300, 1_000, 2_500]),
    ("SpecOps", "Unique Missions Completed", [5, 25, 100, 200, 500]),
    ("Sojourner", "Longest Sojourner Streak", [15, 30, 60, 180, 360]),
    ("Maverick", "Drone Hacks", [250, 1_000, 2_000, 5_000, 10_000]),
    ("Epoch", "Completed Hackstreaks", [2, 4, 8, 30, 60]),
    ("Scout", "Portal Scans Uploaded", [50, 250, 1_000, 3_000, 6_000]),
    ("Recon", "OPR Agreements", [100, 750, 2_500, 5_000, 10_000]),
    ("First Saturday", "First Saturday Events", [1, 6, 12, 24, 36]),
    ("Second Sunday", "Second Sunday Events", [1, 6, 12, 24, 36]),
]


def medal_progress(values: dict):
    """[(medal, stat, value, tier index or -1, next threshold or None)] for stats we have."""
    out = []
    for medal, stat, thresholds in MEDAL_STATS:
        if stat not in values:
            continue
        v = values[stat]
        tier = sum(1 for t in thresholds if v >= t) - 1
        nxt = thresholds[tier + 1] if tier + 1 < len(thresholds) else None
        out.append((medal, stat, v, tier, nxt))
    return out


def onyx_multiple(values: dict, stat: str):
    """For a finished (Onyx) medal: (times done, next target, % toward it), counting
    each further Onyx requirement as one more Onyx (×2, ×3, …). None if not Onyx yet."""
    for _medal, s, thresholds in MEDAL_STATS:
        if s == stat:
            onyx, v = thresholds[-1], values.get(stat, 0)
            if v < onyx:
                return None
            times = v // onyx
            return times, (times + 1) * onyx, int((v - times * onyx) * 100 / onyx)
    return None


# Lifetime AP worth marking on the timeline: 1M, 5M, then every 10M.
def _ap_milestones(top: int):
    marks = [1_000_000, 5_000_000]
    m = 10_000_000
    while m <= top:
        marks.append(m)
        m += 10_000_000
    return [x for x in marks if x <= top]


def timeline_events(history):
    """What changed between saved stats, newest first.

    history is load_history() output. Each event is
    {"at": datetime, "since": datetime of the paste before, "kind", "title", "detail", "tier"}
    with kind "level", "ap" or "medal" ("tier" is the medal tier, or None). An event
    is dated by the first paste that shows it, so it happened at or before "at" and
    after "since". Nothing is made for the first paste: there's nothing to compare.
    """
    events = []
    for (prev_at, prev), (at_text, cur) in zip(history, history[1:]):
        at = datetime.strptime(at_text, TS_FORMAT)
        since = datetime.strptime(prev_at, TS_FORMAT)

        def add(kind, title, detail, tier=None):
            events.append({"at": at, "since": since, "kind": kind, "title": title,
                           "detail": detail, "tier": tier})

        old_level, new_level = prev.get("Level"), cur.get("Level")
        if old_level and new_level and new_level > old_level:
            for lvl in range(old_level + 1, new_level + 1):
                add("level", f"Level {lvl}", "Agent level up")
        old_ap, new_ap = prev.get("Lifetime AP"), cur.get("Lifetime AP")
        if old_ap and new_ap and new_ap > old_ap:
            for mark in _ap_milestones(new_ap):
                if mark > old_ap:
                    add("ap", f"{mark:,} AP", "Lifetime AP milestone")
        for medal, stat, thresholds in MEDAL_STATS:
            old, new = prev.get(stat), cur.get(stat)
            if old is None or new is None or new <= old:
                continue
            for i, t in enumerate(thresholds):
                if old < t <= new:
                    add("medal", medal, TIERS[i], TIERS[i])
            onyx = thresholds[-1]
            for times in range(max(2, old // onyx + 1), new // onyx + 1):
                add("medal", medal, f"Onyx ×{times}", "Onyx")
    events.reverse()  # newest paste first; within a paste keep level, AP, medals order
    order = []
    i = 0
    while i < len(events):
        j = i
        while j < len(events) and events[j]["at"] == events[i]["at"]:
            j += 1
        order += events[i:j][::-1]
        i = j
    return order


def ap_periods(history, kind: str):
    """Lifetime AP gained per calendar year ("year") or month ("month"), newest first.

    [{"key": "2026" or "2026-11", "gain", "end_ap", "partial"}]. A period counts from
    the last paste before it; the first period with no paste before it counts from
    its own first paste, so it's only part of that period ("partial").
    """
    width = 4 if kind == "year" else 7
    periods = {}
    for taken_at, values in history:
        ap = values.get("Lifetime AP")
        if ap is None:
            continue
        key = taken_at[:width]
        first, _last = periods.get(key, (ap, ap))
        periods[key] = (first, ap)
    out, prev_end = [], None
    for key in sorted(periods):
        first, last = periods[key]
        start = prev_end if prev_end is not None else first
        out.append({"key": key, "gain": max(0, last - start), "end_ap": last,
                    "partial": prev_end is None})
        prev_end = last
    return out[::-1]


def estimated_level(values: dict):
    """The level the stats point to, for pastes from before Ingress showed Level:
    the highest level whose Current AP and stat-medal needs are met. Event medals
    can't be seen, so it can only come out lower than the real level, never higher."""
    ap = values.get("Current AP", values.get("Lifetime AP"))
    if ap is None:
        return None
    progress = medal_progress(values)
    have = {t: sum(1 for p in progress if p[3] >= i) for i, t in enumerate(TIERS)}
    level = 1
    for lvl in sorted(LEVELS):
        ap_needed, reqs = LEVELS[lvl]
        if ap >= ap_needed and all(have[t] >= n for t, n in reqs):
            level = lvl
        else:
            break
    return level


def level_timeline(history):
    """Levels reached and Recursions, oldest first, with how long each level took.

    [{"kind": "level" | "recursion", "level", "recursion", "at", "since", "days",
      "estimated"}]. "days" is the time since the level before it (or the Recursion)
    was reached; None for the first one seen, as its start isn't known. "estimated"
    marks a level read from AP and medals because the paste had no Level.
    """
    events, level, recursion, last_at = [], None, None, None
    prev_at = None
    for at_text, values in history:
        at = datetime.strptime(at_text, TS_FORMAT)
        rec = values.get("Recursions", 0)
        lvl = values.get("Level")
        estimated = lvl is None
        if estimated:
            lvl = estimated_level(values)
        if lvl is None:
            prev_at = at
            continue
        if recursion is not None and rec > recursion:
            events.append({"kind": "recursion", "level": 1, "recursion": rec, "at": at,
                           "since": prev_at, "estimated": False,
                           "days": (at - last_at).total_seconds() / 86400 if last_at else None})
            level, last_at = 1, at
        # Before any Recursion or real Level, a rising estimate only means the
        # guess caught up (an event medal it couldn't see), not a level-up.
        if level is not None and lvl > level and not (estimated and last_at is None):
            for reached in range(level + 1, lvl + 1):
                events.append({"kind": "level", "level": reached, "recursion": rec, "at": at,
                               "since": prev_at, "estimated": estimated,
                               "days": (at - last_at).total_seconds() / 86400 if last_at else None})
                last_at = at
        if level is None or lvl > level or (recursion is not None and rec > recursion):
            level = lvl
        recursion = rec
        prev_at = at
    return events


# Streak medals: the stat is a running streak, so it grows one per day while kept up.
STREAK_STATS = {"Longest Sojourner Streak"}
# Monthly events: at most one a month, so pace is one per month, not the measured rate.
MONTHLY_EVENT_STATS = {"First Saturday Events", "Second Sunday Events"}


def medal_pace(conn, agent, stat: str):
    """How much a medal's stat grows a day, or None with no growth measured yet."""
    if stat in STREAK_STATS:
        return 1.0
    if stat in MONTHLY_EVENT_STATS:
        return 1 / 30.44
    rate = stat_daily_rate(conn, agent, stat)
    return rate[0] if rate and rate[0] > 0 else None


def next_level_eta(conn, agent, values: dict):
    """When the next level should come at the agent's pace.

    {"level", "target", "ap_left", "ap_days", "medal_days", "medals": [(medal, tier, days)],
     "days"} — "days" is the later of the AP and medal estimates, None when one
    of them can't be estimated (no pace yet, or not enough medals growing).
    None at level 16 or without a level.
    """
    nl = next_level(values)
    if nl is None:
        return None
    rate = stat_daily_rate(conn, agent, "Lifetime AP")
    ap_pace = rate[0] if rate and rate[0] > 0 else None
    if not nl["ap_left"]:
        ap_days = 0
    else:
        ap_days = math.ceil(nl["ap_left"] / ap_pace) if ap_pace else None

    progress = medal_progress(values)
    chosen, picks, medal_days = set(), [], 0
    # Highest tier first: a medal raised to Onyx also counts as "Platinum or better".
    for tier, short in sorted(nl["missing"], key=lambda m: TIERS.index(m[0]), reverse=True):
        ti = TIERS.index(tier)
        options = []
        for medal, stat, value, have, _nxt in progress:
            if have >= ti or medal in chosen:
                continue
            thresholds = next(t for m, _s, t in MEDAL_STATS if m == medal)
            pace = medal_pace(conn, agent, stat)
            if pace:
                options.append((math.ceil((thresholds[ti] - value) / pace), medal))
        options.sort()
        if len(options) < short:
            medal_days = None
            break
        for days, medal in options[:short]:
            chosen.add(medal)
            picks.append((medal, tier, days))
        medal_days = max(medal_days, options[short - 1][0])
    days = None if ap_days is None or medal_days is None else max(ap_days, medal_days)
    return {"level": nl["level"], "target": nl["target"], "ap_left": nl["ap_left"],
            "ap_pace": ap_pace, "ap_days": ap_days, "medal_days": medal_days,
            "medals": picks, "days": days}


def near_medals(conn, agent, values: dict, limit: int = 5):
    """Medals closest to their next tier, with an estimate from the agent's daily pace.

    [{"medal", "stat", "value", "next", "tier", "times", "left", "pct", "per_day", "days"}]
    A finished (Onyx) medal is counted toward its next Onyx multiple: "times" is that
    multiple (11 for ×11), and "pct" is how far into the current step. "times" is None
    for an ordinary tier. "days" is None when there is no pace yet (or no growth);
    "per_day" is None then too.
    """
    out = []
    for medal, stat, value, tier, nxt in medal_progress(values):
        times = None
        if nxt is None:
            done, nxt, pct = onyx_multiple(values, stat)
            times = done + 1
        else:
            pct = int(value * 100 / nxt)
        per_day = medal_pace(conn, agent, stat)
        left = nxt - value
        out.append({
            "medal": medal, "stat": stat, "value": value, "next": nxt,
            "tier": "Onyx" if times else TIERS[tier + 1], "times": times, "left": left,
            "pct": pct, "per_day": per_day,
            "days": math.ceil(left / per_day) if per_day else None,
        })
    out.sort(key=lambda m: m["pct"], reverse=True)
    return out[:limit]


def next_level(values: dict):
    """What the agent still needs for the next level, from their stats.

    Returns None at level 16 (or without a level). Medal counts are only those
    readable from stats; event, anniversary and retired medals also count in game.
    """
    level = values.get("Level")
    if not level or level >= 16:
        return None
    target = level + 1
    ap_needed, reqs = LEVELS[target]
    # Levels count Current AP (it restarts at 0 after a Recursion; Lifetime AP doesn't).
    ap = values.get("Current AP", values.get("Lifetime AP", 0))
    progress = medal_progress(values)
    have = {t: sum(1 for p in progress if p[3] >= i) for i, t in enumerate(TIERS)}
    missing = [(tier, n - have[tier]) for tier, n in reqs if have[tier] < n]
    closest = []
    for tier, _short in missing:
        ti = TIERS.index(tier)
        candidates = [p for p in progress if p[3] == ti - 1 and p[4]]
        candidates.sort(key=lambda p: p[2] / p[4], reverse=True)
        closest += [(p[0], p[1], p[2], p[4], tier) for p in candidates[:2]]
    return {
        "level": level, "target": target, "ap": ap, "ap_target": ap_needed,
        "ap_left": max(0, ap_needed - ap), "reqs": reqs, "have": have,
        "missing": missing, "closest": closest,
    }


# Anomaly/event series that have their own stats. A series counts as ended for
# an agent when none of its stats grew over the recent stats history.
EVENT_SERIES = {
    "Orion": ["Orion Tokens", "Orion Link And Field Points"],
    "Apollo": ["Apollo Tokens", "Apollo Mod Battle Points"],
    "Cygnus": ["Cygnus Tokens", "Cygnus Battle Beacons"],
}
EVENT_WINDOW_DAYS = 21     # look back this far for growth
EVENT_MIN_HISTORY_DAYS = 3 # with less history than this, don't judge


def ended_event_stats(conn, agent_id: int, now: datetime = None):
    """Stats of event series that look over (no growth lately, or never in the stats)."""
    now = now or datetime.now()
    latest = latest_snapshot(conn, agent_id)
    if latest is None:
        return set()
    first = conn.execute("SELECT MIN(taken_at) FROM stat_snapshots WHERE agent_id = ?", (agent_id,)).fetchone()[0]
    span = (latest["taken_at"] - datetime.strptime(first, TS_FORMAT)).days if first else 0
    base = latest_snapshot(conn, agent_id, before=now - timedelta(days=EVENT_WINDOW_DAYS))
    if base is None:
        row = conn.execute("SELECT * FROM stat_snapshots WHERE agent_id = ? ORDER BY taken_at LIMIT 1",
                           (agent_id,)).fetchone()
        base = _snapshot(row)
    ended = set()
    for series, names in EVENT_SERIES.items():
        values = [latest["values"].get(n) for n in names]
        if all(v is None for v in values):
            ended.update(names)  # not in the stats at all: not running for this agent
            continue
        if span < EVENT_MIN_HISTORY_DAYS:
            continue
        grew = any(latest["values"].get(n) is not None and latest["values"].get(n, 0) > base["values"].get(n, 0)
                   for n in names)
        if not grew:
            ended.update(names)
    return ended


def list_goals(conn, agent_id: int):
    order = " ".join(f"WHEN '{p}' THEN {i}" for i, p in enumerate(PERIODS))
    return conn.execute(
        f"SELECT * FROM goals WHERE agent_id = ? ORDER BY CASE period {order} END, stat",
        (agent_id,),
    ).fetchall()


def get_goal(conn, owner_id: int, goal_id: int):
    return conn.execute(
        "SELECT g.* FROM goals g JOIN agents a ON a.id = g.agent_id WHERE g.id = ? AND a.owner_id = ?",
        (goal_id, owner_id),
    ).fetchone()


def set_goal(conn, agent_id: int, stat: str, period: str, target: int, now: datetime,
             note: str = "", start_value: int = None):
    """Create the goal, or change the target of the same stat + period. Returns its id."""
    conn.execute(
        "INSERT INTO goals (agent_id, stat, period, target, created_at, note, start_value) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(agent_id, stat, period) DO UPDATE SET "
        "target = excluded.target, note = excluded.note, start_value = excluded.start_value",
        (agent_id, stat, period, target, _ts(now), note, start_value),
    )
    goal_id = conn.execute(
        "SELECT id FROM goals WHERE agent_id = ? AND stat = ? AND period = ?", (agent_id, stat, period)
    ).fetchone()["id"]
    # A new target deserves fresh reminders.
    conn.execute("DELETE FROM goal_alerts WHERE goal_id = ?", (goal_id,))
    return goal_id


def delete_goal(conn, goal_id: int):
    conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))


def periodic_goals(conn):
    """Every non-lifetime goal of every user, with the owner and agent name."""
    return conn.execute(
        "SELECT g.*, a.owner_id, a.name AS agent_name FROM goals g JOIN agents a ON a.id = g.agent_id "
        "WHERE g.period != 'lifetime'"
    ).fetchall()


def goal_progress(conn, goal, now: datetime) -> dict:
    start, end, key = period_window(goal["period"], now)
    latest = latest_snapshot(conn, goal["agent_id"])
    base_at = None
    if goal["period"] == "lifetime":
        done = latest["values"].get(goal["stat"], 0) if latest else 0
    else:
        gained = gain_between(conn, goal["agent_id"], goal["stat"], start, end)
        done = gained["gain"] if gained else 0
        base_at = gained["base_at"] if gained else None
    target = goal["target"]
    start_value = goal["start_value"] if goal["period"] == "lifetime" else None
    if start_value is not None and target > start_value:
        pct = max(0, math.floor((done - start_value) * 100 / (target - start_value)))
    else:
        pct = math.floor(done * 100 / target) if target > 0 else 100
    return {
        "key": key,
        "start": start,
        "end": end,
        "done": done,
        "target": target,
        "pct": pct,
        "remaining": max(0, target - done),
        "complete": done >= target,
        "latest_at": latest["taken_at"] if latest else None,
        "base_at": base_at,
    }


def mark_alert(conn, goal_id: int, period_key: str, kind: str, now: datetime) -> bool:
    """Record that an alert was sent; False if it already had been this period."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO goal_alerts (goal_id, period_key, kind, sent_at) VALUES (?, ?, ?, ?)",
        (goal_id, period_key, kind, _ts(now)),
    )
    return cur.rowcount == 1


# ---------------------------------------------------------------------------
# Leaderboards (pasted by the user, e.g. from the-grid.blue)
# ---------------------------------------------------------------------------

_NAME = r"[A-Za-z0-9_]*[A-Za-z][A-Za-z0-9_]*"
_NUMBER = r"\d[\d,]*(?:\.\d+)?\s*[kKmM]?"
# "#4 SRajaneththi 244,060", "🥇 mistybeast - 391642", "cristy92 163477"
ENTRY_LINE_RE = re.compile(
    rf"^\s*(?:#?\d{{1,4}}[.)]?\s+)?(?:[^\w\s]+\s*)?({_NAME})(?:\s*[-–—:|]\s*|\s+)({_NUMBER})\s*$"
)
# The leaderboard page copied as text: name, location and score on separate lines.
NAME_LINE_RE = re.compile(rf"^\s*(?:[^\w\s]+\s*)?({_NAME})\s*$")
NUMBER_LINE_RE = re.compile(rf"^\s*({_NUMBER})\s*$")


def parse_leaderboard(text: str):
    """Pasted leaderboard -> [(name, value), ...] (highest first), or []."""
    found = {}
    pending = None
    for line in text.splitlines():
        m = ENTRY_LINE_RE.match(line)
        if m:
            value = parse_amount(m[2])
            if value is not None:
                found[m[1]] = value
            pending = None
            continue
        m = NUMBER_LINE_RE.match(line)
        if m and pending:
            value = parse_amount(m[1])
            if value is not None:
                found[pending] = value
            pending = None
            continue
        m = NAME_LINE_RE.match(line)
        if m and pending is None:
            pending = m[1]
    return sorted(found.items(), key=lambda kv: -kv[1])


def save_leaderboard(conn, agent_id: int, stat: str, entries, now: datetime):
    conn.execute(
        "INSERT INTO leaderboards (agent_id, stat, entries, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(agent_id, stat) DO UPDATE SET entries = excluded.entries, updated_at = excluded.updated_at",
        (agent_id, stat, json.dumps(entries), _ts(now)),
    )


def _board(row):
    if row is None:
        return None
    return {
        "stat": row["stat"],
        "entries": [tuple(e) for e in json.loads(row["entries"])],
        "updated_at": datetime.strptime(row["updated_at"], TS_FORMAT),
    }


def get_leaderboard(conn, agent_id: int, stat: str):
    return _board(conn.execute(
        "SELECT * FROM leaderboards WHERE agent_id = ? AND stat = ?", (agent_id, stat)
    ).fetchone())


def list_leaderboards(conn, agent_id: int):
    rows = conn.execute("SELECT * FROM leaderboards WHERE agent_id = ? ORDER BY stat", (agent_id,))
    return [_board(row) for row in rows]


def delete_leaderboard(conn, agent_id: int, stat: str):
    conn.execute("DELETE FROM leaderboards WHERE agent_id = ? AND stat = ?", (agent_id, stat))


# ---------------------------------------------------------------------------
# Excel leaderboard exports (the-grid.blue "Rankings" sheet)
# ---------------------------------------------------------------------------

# the-grid's category names that differ from the Ingress stat names.
GRID_CATEGORIES = {
    "topagents": "Lifetime AP", "portalsvisited": "Unique Portals Visited",
    "mucaptured": "Mind Units Captured", "fieldscreated": "Control Fields Created",
    "fieldsdestroyed": "Enemy Fields Destroyed", "linksdestroyed": "Enemy Links Destroyed",
    "longestlink": "Longest Link Ever Created", "timeportalheld": "Max Time Portal Held",
    "timelinkmaintained": "Max Time Link Maintained", "timefieldheld": "Max Time Field Held",
    "linklengthdays": "Max Link Length x Days", "musdays": "Largest Field MUs x Days",
}
_STAT_BY_NORM = {_norm(name): name for name in STAT_FIELDS}
MAX_SHEET_ROWS = 50_000


def grid_stat(category: str):
    """the-grid category -> Ingress stat name, or None for event-only categories."""
    key = _norm(category or "")
    stat = GRID_CATEGORIES.get(key) or _STAT_BY_NORM.get(key)
    return stat if stat in STAT_INDEX and stat not in ("Level", "Current AP") else None


def parse_grid_workbook(data: bytes):
    """Excel export -> ({stat: [(name, value), ...]}, [skipped categories]).

    Uses the first sheet with Category, Agent and Value columns. Raises
    StatsError when there's no such sheet.
    """
    import io
    import openpyxl  # only needed for uploads

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise StatsError("I couldn't open that file as an Excel workbook.") from exc
    try:
        for ws in wb.worksheets:
            rows = ws.iter_rows(values_only=True)
            header = [_norm(str(c or "")) for c in next(rows, ())]
            try:
                cat_i, name_i, val_i = (header.index(h) for h in ("category", "agent", "value"))
            except ValueError:
                continue
            boards, skipped = {}, []
            for n, row in enumerate(rows):
                if n >= MAX_SHEET_ROWS:
                    break
                if len(row) <= max(cat_i, name_i, val_i):
                    continue
                category, name, value = row[cat_i], row[name_i], row[val_i]
                if not category or not name or value is None:
                    continue
                stat = grid_stat(str(category))
                if stat is None:
                    if category not in skipped:
                        skipped.append(str(category))
                    continue
                amount = value if isinstance(value, (int, float)) else parse_amount(str(value))
                if amount is None:
                    continue
                board = boards.setdefault(stat, {})
                board[str(name).strip()] = int(amount)
            boards = {
                stat: sorted(entries.items(), key=lambda kv: -kv[1])
                for stat, entries in boards.items() if entries
            }
            return boards, skipped
    finally:
        wb.close()
    raise StatsError("I couldn't find a sheet with Category, Agent and Value columns.")


def rivals(board, me: str):
    """The board's entries other than the agent themself."""
    return [(name, value) for name, value in board["entries"] if name.lower() != me.lower()]


def ranking(board, me: str, my_value: int):
    """[(rank, name, value, is_me), ...] with the agent placed by their own latest value."""
    others = rivals(board, me)
    rows = sorted(
        [(name, value, False) for name, value in others] + [(me, my_value, True)],
        key=lambda r: (-r[1], not r[2]),  # on a tie the rival stays ahead
    )
    return [(i + 1, name, value, is_me) for i, (name, value, is_me) in enumerate(rows)]


def my_rank(board, me: str, my_value: int) -> int:
    return 1 + sum(1 for _, value in rivals(board, me) if value >= my_value)


def next_rival(board, me: str, my_value: int):
    """The lowest-scoring rival still at or above my_value, or None if you're top."""
    ahead = [(name, value) for name, value in rivals(board, me) if value >= my_value]
    return min(ahead, key=lambda kv: kv[1]) if ahead else None


def passed_rivals(board, me: str, old_value: int, new_value: int):
    """Rivals overtaken by going from old_value to new_value, highest first."""
    return sorted(
        ((name, value) for name, value in rivals(board, me) if old_value <= value < new_value),
        key=lambda kv: -kv[1],
    )
