# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Flat tracker: a local FastAPI + SQLite app for flat leads in Ahmedabad.

Serves the single-page UI, a small JSON API, and photos and videos straight from disk,
filed as photos/<source>/<price band>/<area>/<society>/<flat name> #<id>/.
On macOS, follow-ups are mirrored into the active profile's list in Apple Reminders, and ticks or moved days
can be pulled back. Pinned flats get their nearest hospital, park, derasar and mandir via Google,
and their nearest main road via OpenStreetMap. Every place a lookup finds is kept for the map's place dots.
Google data is cleared GOOGLE_KEEP_DAYS after it was fetched.
Profiles keep separate sets of leads: each has its own database, photo tree and Reminders list under
DATA_DIR/profiles/<name>/, one is active at a time, and the UI switches between them without a restart.
Run with `uv run app.py`, or `./start.sh` to also open Firefox.
"""

import json
import math
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlencode, urlparse

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

HERE = Path(__file__).parent
# Data lives outside the code folder so a code reset never touches leads or photos.
DATA_DIR = Path(os.environ.get("FLATHUNT_DIR", Path.home() / "FlatHunt")).expanduser()
PROFILES_DIR = DATA_DIR / "profiles"
DEFAULT_PROFILE = "Default"
ACTIVE_PROFILE_FILE = DATA_DIR / "active-profile.txt"  # the profile to open at the next start
# Profile names double as folder names, so letters, digits, spaces, "-" and "_" only, and no leading dot.
PROFILE_NAME = r"^\w[\w -]{0,39}$"
# The active profile's files; use_profile() repoints them. Everything else in DATA_DIR (the Google key,
# highways.json) is shared by every profile.
PROFILE = DEFAULT_PROFILE
DB_PATH = PROFILES_DIR / PROFILE / "flats.db"
PHOTOS_DIR = PROFILES_DIR / PROFILE / "photos"
PORT = 8765  # off 8000/8080 so it doesn't fight other dev servers
APP_URL = f"http://127.0.0.1:{PORT}"
# Off on Linux, and with FLATHUNT_REMINDERS=off for running on a Mac without touching Reminders.
REMINDERS_ON = sys.platform == "darwin" and os.environ.get("FLATHUNT_REMINDERS") != "off"
# The active profile's Apple Reminders list that follow-ups are mirrored into; None turns syncing off.
REMINDERS_LIST = "Flat Hunt" if REMINDERS_ON else None
# Flat fields a reminder shows; editing any of them refreshes the flat's open reminders.
REMINDER_FIELDS = ("name", "society", "area", "contact")

STATUSES = ("New", "Visited", "Shortlisted", "Rejected")
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}  # what Firefox renders; HEIC is not one
VIDEO_EXTS = {".mp4", ".m4v", ".webm", ".mov"}  # played in the UI's viewer; keep in sync with VIDEO_RE in index.html
# Short links carry no coordinates, so these are the only hosts we fetch to expand.
SHORT_LINK_HOSTS = {"maps.app.goo.gl", "goo.gl"}
# Image hosts of the listing sites the import bookmark reads (index.html's listingBookmark), and the only hosts
# the photo import fetches from. Add a site's image host here when adding its reader. The listing sites themselves
# answer our server with bot blocks (housing.com does), which is why the import reads pages in the browser.
LISTING_PHOTO_HOSTS = (".housingcdn.com",)
# (upper bound in lakhs, exclusive; folder name). Keep in sync with the price bins in
# index.html so photo folders match the map colours. Edit freely: the next start moves folders.
PRICE_BANDS = ((50, "Under 50 L"), (55, "50-55 L"), (60, "55-60 L"), (65, "60-65 L"), (float("inf"), "65+ L"))

# Ordered by precision: !3d/!4d is the dropped pin; a bare "lat,lng" pair comes from
# @lat,lng,zoom (viewport centre), ?q=lat,lng, or right-click "copy coordinates".
# The lookbehind stops "123.5" from matching as "23.5".
COORD_PATTERNS = (
    re.compile(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)"),
    re.compile(r"(?<![\d.])(-?\d{1,2}\.\d+),\s*\+?(-?\d{1,3}\.\d+)"),
)

# Nearby places, one row per kind per pinned flat.
NEARBY_KINDS = ("hospital", "park", "derasar", "mandir", "highway")
NEARBY_FIELDS = ("name", "lat", "lng", "straight_m", "road_m", "road_s", "fetched_at")  # what the API returns per kind
NEARBY_RADIUS_M = 5000  # places further than this from the pin don't count
# Google lets its place coordinates be stored this long. init() clears lookups older than this at every start,
# and the Flats page then asks for a fresh lookup. Keep in sync with KEEP_DAYS in index.html.
GOOGLE_KEEP_DAYS = 30
# For the owner only Shwetambar derasars and Sthanakvasi upashrays count as "derasar". These words in a name
# mean a Digambar temple or a Jain dining hall instead.
# ponytail: name check only. A Digambar temple named just "Jain Mandir" still counts, since Google has no
# field for the sect; a per-place allow or block list would fix that, if it ever shows up.
NOT_DERASAR = ("digambar", "digamber", "દિગંબર", "दिगंबर", "bhojanshala")
# (kind, text query, Google place type or None, words that disqualify a result's name). Tune a search here.
# A kind may have several searches; the nearest result across them wins.
PLACE_SEARCHES = (
    ("hospital", "hospital", "hospital", ()),
    ("park", "park", "park", ()),
    # ponytail: name check only. A Jain temple whose name lacks "jain" and "derasar" still counts as a mandir;
    # checking each result's types would catch it, if that ever matters.
    ("mandir", "mandir", "hindu_temple", ("jain", "derasar")),
    # Google has no Jain temple type, so the text queries do the work. Two of them: the derasar query alone
    # leaves out upashrays that the upashray query finds.
    ("derasar", "Jain derasar", None, NOT_DERASAR),
    ("derasar", "Jain upashray", None, NOT_DERASAR),
)
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
ROUTES_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
# Tried in order: the main Overpass server often answers 502 "at capacity", so a public mirror backs it up.
OVERPASS_URLS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter")
HIGHWAY_BBOX = (22.90, 72.35, 23.20, 72.75)  # south, west, north, east: Ahmedabad and its ring road
EARTH_RADIUS_M = 6371000

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS flats (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    bhk REAL,
    society TEXT,
    area TEXT,
    price_lakh REAL,
    carpet_sqft INTEGER,
    full_build_sqft INTEGER,
    floor TEXT,
    source TEXT,
    source_url TEXT,
    contact TEXT,
    maps_link TEXT,
    lat REAL,
    lng REAL,
    status TEXT NOT NULL DEFAULT 'New' CHECK (status IN {STATUSES!r}),
    last_update TEXT NOT NULL,
    photo_dir TEXT
);
-- The timeline. A row with a due date is a follow-up (body = what to do); without one it's a plain note.
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    flat_id INTEGER NOT NULL REFERENCES flats(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL,
    due TEXT,
    state TEXT CHECK (state IN ('open', 'done', 'cancelled')),
    closed_at TEXT,
    reminder_id TEXT  -- the matching Apple Reminders item; NULL until synced, and again once deleted
);
-- Nearest place of each kind to a flat's pin. Cleared when the pin moves, since it describes the old spot.
CREATE TABLE IF NOT EXISTS nearby (
    flat_id INTEGER NOT NULL REFERENCES flats(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN {NEARBY_KINDS!r}),
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    straight_m INTEGER NOT NULL,
    road_m INTEGER,  -- NULL when Google found no driving route or the route lookup failed
    road_s INTEGER,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (flat_id, kind)
);
-- Every place a lookup found, for the map's place dots. A place found again gets a new fetched_at.
CREATE TABLE IF NOT EXISTS places (
    id TEXT PRIMARY KEY,  -- Google's place id, so a place found from several flats is stored once
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    fetched_at TEXT NOT NULL
);
"""
# Columns added after the first version; init() adds them to databases created before them.
ADDED_COLUMNS = {
    "flats": {"society": "TEXT", "photo_dir": "TEXT", "full_build_sqft": "INTEGER", "source_url": "TEXT"},
    "notes": {
        "due": "TEXT",
        "state": "TEXT CHECK (state IN ('open', 'done', 'cancelled'))",
        "closed_at": "TEXT",
        "reminder_id": "TEXT",
    },
}


class FlatPatch(BaseModel):
    """Editable lead fields. On PATCH only the fields the client sent are written."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(None, min_length=1)  # the unit, e.g. "B-702"
    bhk: float | None = None
    society: str | None = None
    area: str | None = None
    price_lakh: float | None = None  # lakhs, because that's how Ahmedabad listings quote
    carpet_sqft: int | None = None
    full_build_sqft: int | None = None  # super built-up; the market rate per sq ft is quoted on this
    floor: str | None = None  # free text such as "7 of 12"
    source: str | None = None
    source_url: str | None = None  # the listing, chat or page the lead came from; the UI links it only if http(s)
    contact: str | None = None
    maps_link: str | None = None
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    status: Literal[STATUSES] | None = None


class FlatCreate(FlatPatch):
    """A new lead needs at least a name; everything else can come later."""

    name: str = Field(min_length=1)


class NoteIn(BaseModel):
    """One timeline entry: a note, or a follow-up when it has a due date."""

    model_config = ConfigDict(str_strip_whitespace=True)

    body: str = Field(min_length=1)
    due: date | None = None


class PhotoImport(BaseModel):
    """Photo URLs the import bookmark found on a listing, to download into the new flat's folder."""

    urls: list[str] = Field(max_length=60)


class NotePatch(BaseModel):
    """Close a follow-up as done or cancelled, reopen one closed by mistake, and/or move it to another day."""

    state: Literal["open", "done", "cancelled"] | None = None
    due: date | None = None

    @model_validator(mode="after")
    def needs_a_change(self):
        """An empty PATCH is a client bug, so it gets a 422 rather than a silent no-op."""
        if self.state is None and self.due is None:
            raise ValueError("Send state, due, or both")
        return self


class ProfileIn(BaseModel):
    """The profile to switch to; a name that doesn't exist yet creates it."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(pattern=PROFILE_NAME)


def now() -> str:
    """Local wall-clock time, ISO to the second. Single user, single machine, so no UTC."""
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def db(path: Path | None = None):
    """Yield a connection that commits on success, rolls back on error, and always closes.

    Opens the active profile's database unless given a path. Work that waits on the network between two db()
    calls passes the path it started with, so a profile switch meanwhile can't send its writes to the other profile.
    """
    con = sqlite3.connect(path or DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init() -> None:
    """Create or upgrade the database, then line every flat's photo folder up with its fields."""
    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript(SCHEMA)
        for table, columns in ADDED_COLUMNS.items():
            have = {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}
            for col, decl in columns.items():
                if col not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        migrate_follow_ups(con)
        # The owner's call: keep Google's data no longer than Google allows. A flat's nearby rows share one
        # fetched_at, so they go together and the lead reads "not looked up" again.
        # ponytail: checked at start only, as asked. An app left running for weeks keeps older rows until it restarts.
        cutoff = (datetime.now() - timedelta(days=GOOGLE_KEEP_DAYS)).isoformat(timespec="seconds")
        for table in ("nearby", "places"):
            con.execute(f"DELETE FROM {table} WHERE fetched_at < ?", (cutoff,))
        # Migrates old photos/<id> folders and re-files everything after a PRICE_BANDS edit.
        for row in con.execute("SELECT * FROM flats").fetchall():
            try:
                sync_photo_dir(con, dict(row))
            except OSError as exc:  # one stuck folder shouldn't stop the app from starting
                print(f"Couldn't move photos for flat {row['id']}: {exc}")
        # Open follow-ups made before the Reminders sync existed (or just migrated) get their reminder now.
        for row in con.execute("SELECT id FROM notes WHERE state = 'open' AND reminder_id IS NULL").fetchall():
            try:
                sync_reminder(con, row["id"])
            except HTTPException as exc:  # Reminders saying no shouldn't stop the app from starting either
                print(f"Couldn't add follow-up {row['id']} to Reminders: {exc.detail}")


def migrate_follow_ups(con: sqlite3.Connection) -> None:
    """Older databases kept one follow-up as two columns on flats. Move each into the timeline, then drop them."""
    have = {row["name"] for row in con.execute("PRAGMA table_info(flats)")}
    if "next_follow_up" not in have:
        return
    label = "NULLIF(follow_up_label, '')" if "follow_up_label" in have else "NULL"  # the label came in a later version
    con.execute(
        "INSERT INTO notes (flat_id, created_at, body, due, state) "
        f"SELECT id, last_update, COALESCE({label}, 'Follow up'), next_follow_up, 'open' "
        "FROM flats WHERE next_follow_up IS NOT NULL"
    )
    for col in ("next_follow_up", "follow_up_label"):
        if col in have:
            con.execute(f"ALTER TABLE flats DROP COLUMN {col}")


def move_into_profiles() -> bool:
    """One-time move from the single-profile layout: DATA_DIR/flats.db and photos/ become the Default profile.

    Item by item and never over something already there, so a move cut short finishes at the next start.
    Photo paths in the database are relative to the photos folder, so they stay valid. The rollback journal
    goes along in case a crash left one: SQLite needs it next to the database to undo a half-written edit.
    Returns whether the database moved, i.e. this start is the first one with profiles.
    """
    target = PROFILES_DIR / DEFAULT_PROFILE
    moved = False
    for item in ("flats.db", "flats.db-journal", "photos"):
        src, dst = DATA_DIR / item, target / item
        if src.exists() and not dst.exists():
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(src, dst)  # a rename, since both sit under DATA_DIR
            moved = moved or item == "flats.db"
        elif src.exists():
            print(f"Left {src} alone: {dst} already exists")
    return moved


def open_at_start() -> None:
    """Move an old single-profile install into Default, then open the profile that was active last.

    Reminders made before profiles link to the flat without naming a profile, so the first start rewrites
    the open ones. ponytail: once only; if Reminders refuses then, those links keep opening the active profile.
    """
    moved = move_into_profiles()
    use_profile(DEFAULT_PROFILE if moved else saved_profile())
    if moved:
        try:
            with db() as con:
                sync_open_reminders(con)
        except HTTPException as exc:
            print(f"Couldn't update the links in Reminders: {exc.detail}")


def profile_names() -> list[str]:
    """Every profile folder under PROFILES_DIR, sorted."""
    if not PROFILES_DIR.is_dir():
        return []
    return sorted(p.name for p in PROFILES_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))


def saved_profile() -> str:
    """The profile that was active when the app last switched, or Default if that one is gone."""
    name = ACTIVE_PROFILE_FILE.read_text().strip() if ACTIVE_PROFILE_FILE.exists() else ""
    return name if name in profile_names() else DEFAULT_PROFILE


def reminders_list(profile: str) -> str:
    """The Reminders list a profile's follow-ups go to. Default keeps the list it had before profiles existed."""
    return "Flat Hunt" if profile == DEFAULT_PROFILE else f"Flat Hunt ({profile})"


def use_profile(name: str) -> None:
    """Point the app at a profile's database, photos and Reminders list, creating the profile if new, and remember it.

    ponytail: module globals, fine for one user in one process. A request that is mid-way through when the
    switch lands may finish against the other profile; the slow, network-bound ones pin their database (see db()).
    """
    global PROFILE, DB_PATH, PHOTOS_DIR, REMINDERS_LIST
    folder = PROFILES_DIR / name
    PROFILE, DB_PATH, PHOTOS_DIR = name, folder / "flats.db", folder / "photos"
    REMINDERS_LIST = reminders_list(name) if REMINDERS_ON else None
    init()  # creates a new profile's folders and schema; for an existing one, the same upkeep as at start
    # Written after init(), so a profile that fails to open doesn't become the one the next start opens.
    ACTIVE_PROFILE_FILE.write_text(name)


def fetch_flat(con: sqlite3.Connection, flat_id: int) -> dict:
    """Load one flat row as a dict, or raise 404."""
    row = con.execute("SELECT * FROM flats WHERE id = ?", (flat_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Flat not found")
    return dict(row)


def add_note(con: sqlite3.Connection, flat_id: int, body: str, due: str | None = None) -> int:
    """Append a timeline entry (an open follow-up if it has a due date), bump the flat's last_update, return its id."""
    ts = now()
    note_id = con.execute(
        "INSERT INTO notes (flat_id, created_at, body, due, state) VALUES (?, ?, ?, ?, ?)",
        (flat_id, ts, body, due, "open" if due else None),
    ).lastrowid
    con.execute("UPDATE flats SET last_update = ? WHERE id = ?", (ts, flat_id))
    return note_id


def attach_timeline(flat: dict, notes: list[dict]) -> dict:
    """Add the timeline, plus the earliest open follow-up as next_follow_up/follow_up_label for sorting and display."""
    flat["notes"] = notes
    open_ups = sorted((n for n in notes if n["state"] == "open"), key=lambda n: n["due"])
    flat["next_follow_up"] = open_ups[0]["due"] if open_ups else None
    flat["follow_up_label"] = open_ups[0]["body"] if open_ups else None
    flat["open_follow_ups"] = len(open_ups)
    return flat


def price_band(lakh: float | None) -> str:
    """Folder name for a price, e.g. 57 -> "55-60 L". Lower bound inclusive."""
    if lakh is None:
        return "No price"
    return next(label for limit, label in PRICE_BANDS if lakh < limit)


def folder_name(value: str | None, fallback: str) -> str:
    """Make a field safe as a single folder name: no separators or control chars, no leading dot."""
    text = re.sub(r"[/:\\\x00-\x1f]", "-", (value or "").strip()).lstrip(".").strip()
    return text[:80] or fallback  # 80 chars keeps even Gujarati names under APFS's 255-byte limit


def photo_rel_path(flat: dict) -> str:
    """Where a flat's photos belong, relative to PHOTOS_DIR. The #id keeps same-named flats apart."""
    return "/".join((
        folder_name(flat["source"], "No source"),
        price_band(flat["price_lakh"]),
        folder_name(flat["area"], "No area"),
        folder_name(flat["society"], "No society"),
        f"{folder_name(flat['name'], 'Unnamed')} #{flat['id']}",
    ))


def _remove_if_empty_dir(folder: Path) -> bool:
    """Remove folder if it exists and holds nothing other than Finder's .DS_Store."""
    if not folder.is_dir() or any(p.name != ".DS_Store" for p in folder.iterdir()):
        return False
    (folder / ".DS_Store").unlink(missing_ok=True)
    folder.rmdir()
    return True


def prune_empty_parents(folder: Path) -> None:
    """Remove folders a move left empty, walking up to (not including) PHOTOS_DIR."""
    while folder != PHOTOS_DIR and PHOTOS_DIR in folder.parents and _remove_if_empty_dir(folder):
        folder = folder.parent


def _move_dir_contents(src: Path, dst: Path) -> None:
    """Move all saved items from src into an existing dst without overwriting collisions."""
    items = [p for p in src.iterdir() if p.name != ".DS_Store"]
    for item in items:
        if (dst / item.name).exists():
            raise FileExistsError(f"Destination already contains {dst / item.name}")
    for item in items:
        shutil.move(item, dst / item.name)
    (src / ".DS_Store").unlink(missing_ok=True)
    src.rmdir()


def sync_photo_dir(con: sqlite3.Connection, flat: dict) -> None:
    """Move a flat's photo folder to match its current fields, then record the new path.

    Callers run this inside the transaction that changed the fields: the move happens
    before the path is written, so a failed move raises and rolls the whole edit back.
    """
    target = photo_rel_path(flat)
    current = flat["photo_dir"] or str(flat["id"])  # flats from before this layout used photos/<id>
    src, dst = PHOTOS_DIR / current, PHOTOS_DIR / target
    if current != target and src.is_dir():
        # Stage outside src's parent tree first so case-only ancestor renames on macOS
        # (e.g. "bopal" -> "Bopal") can prune the old casing and recreate the new one.
        staging = PHOTOS_DIR / f".moving-{flat['id']}-{uuid.uuid4().hex[:8]}"
        shutil.move(src, staging)
        try:
            prune_empty_parents(src.parent)
            dst.parent.mkdir(parents=True, exist_ok=True)
            _remove_if_empty_dir(dst)  # clear an empty or .DS_Store-only target leftover
            if dst.exists():
                _move_dir_contents(staging, dst)
            else:
                shutil.move(staging, dst)
        except Exception:
            if staging.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(staging, src)
            raise
    dst.mkdir(parents=True, exist_ok=True)
    if flat["photo_dir"] != target:
        con.execute("UPDATE flats SET photo_dir = ? WHERE id = ?", (target, flat["id"]))


# Runs under `osascript -l JavaScript` (JXA). JS dates sidestep AppleScript's locale-dependent date parsing,
# and values arrive as argv rather than spliced into source, so quotes in a note can't break the script.
# argv: action (upsert | complete | delete), list name, reminder id ('' for none), title, notes, due (YYYY-MM-DD).
# Prints the reminder's id, or nothing once it's gone.
# argv for pull: 'pull', list name, then one reminder id per arg. Prints a JSON list, one entry per id.
# argv for whole lists: 'rename-list', list name, new name; or 'delete-list', list name. A missing list is a no-op.
REMINDER_JXA = """
function addDays(t, n) { const x = new Date(t); x.setDate(x.getDate() + n); return x; }

// Read-only: whether each reminder still exists, whether it's ticked off, and its due day in local time.
// dueDate(), not alldayDueDate(): scripting reports an allday date even for timed reminders (see upsert below),
// while dueDate() is midnight for an all-day reminder and the real time otherwise, so its local day is right both ways.
function pull(app, ids) {
  const day = (t) => t && [t.getFullYear(), t.getMonth() + 1, t.getDate()].map((n) => String(n).padStart(2, '0')).join('-');
  return JSON.stringify(ids.map((id) => {
    const r = app.reminders.byId(id);
    try { r.id(); } catch (e) { return {id, exists: false}; }  // deleted by hand in Reminders
    return {id, exists: true, completed: r.completed(), due: day(r.dueDate())};
  }));
}

function run(argv) {
  const [action, listName, id, title, notes, due] = argv;
  const app = Application('Reminders');
  if (action === 'pull') return pull(app, argv.slice(2));
  if (action === 'rename-list' || action === 'delete-list') {
    const list = app.lists.byName(listName);
    try { list.id(); } catch (e) { return ''; }  // the profile never had a follow-up, so it never got a list
    if (action === 'delete-list') app.delete(list); else list.name = argv[2];
    return '';
  }
  let r = null;
  if (id) {
    r = app.reminders.byId(id);
    try { r.id(); } catch (e) { r = null; }  // deleted by hand in Reminders
  }
  if (action === 'delete') { if (r) app.delete(r); return ''; }
  if (action === 'complete') { if (r) r.completed = true; return r ? id : ''; }

  const [y, m, d] = due.split('-').map(Number);
  if (!r) {
    let list = app.lists.byName(listName);
    try { list.id(); } catch (e) { list = app.List({name: listName}); app.lists.push(list); }
    r = app.Reminder({name: title, body: notes});
    list.reminders.push(r);
    r.alldayDueDate = new Date(y, m - 1, d);
    return r.id();
  }
  r.name = title;
  r.body = notes;
  r.completed = false;  // one-way: the follow-up is open, so the reminder is too
  const old = r.dueDate();
  // Scripting reports an allday date even for timed reminders, so a time shows only as a non-midnight due.
  // ponytail: a time set by hand to exactly 00:00 reads as all-day and is dropped on the next sync.
  if (old && (old.getHours() || old.getMinutes())) {
    // A time was added by hand in Reminders: move the day only. The alert follows, since setting due sets remind-me too.
    const days = Math.round((Date.UTC(y, m - 1, d) - Date.UTC(old.getFullYear(), old.getMonth(), old.getDate())) / 864e5);
    if (days) r.dueDate = addDays(old, days);
  } else {
    r.alldayDueDate = new Date(y, m - 1, d);
  }
  return r.id();
}
"""


def call_reminders(*args: str) -> str:
    """Run REMINDER_JXA with args and return what it prints.

    Any failure raises a 502. Callers sit inside a db() transaction, so the edit rolls back and
    the page shows the error: a follow-up is never saved without its reminder.
    """
    try:
        result = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", REMINDER_JXA, *args],
            capture_output=True, text=True, timeout=60, check=True,
        )
    except subprocess.CalledProcessError as exc:  # e.g. "Not authorized to send Apple events to Reminders"
        raise HTTPException(502, f"Reminders sync failed, nothing was saved: {exc.stderr.strip()}")
    except subprocess.TimeoutExpired:  # the first run waits on macOS's "allow access to Reminders" prompt
        raise HTTPException(502, "Reminders didn't answer within 60 s, nothing was saved. Look for a permission prompt.")
    return result.stdout.strip()


def sync_reminder(con: sqlite3.Connection, note_id: int) -> None:
    """Mirror one follow-up into Apple Reminders: open is created or updated, done is ticked off, cancelled is deleted.

    One-way, the app is the source of truth. Runs inside the caller's transaction, so a failed sync rolls the edit back.
    """
    if REMINDERS_LIST is None:
        return
    note = con.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    if note["due"] is None:  # a plain note, not a follow-up
        return
    if note["state"] == "open":
        flat = fetch_flat(con, note["flat_id"])
        title = f"{' '.join(note['body'].split())} ({', '.join(filter(None, (flat['name'], flat['society'])))})"
        # The link names the profile, so a click switches to it before opening the flat (index.html's start()).
        link = f"{APP_URL}/?profile={quote(PROFILE, safe='')}#/flat/{flat['id']}"
        details = (flat["contact"] and f"Contact: {flat['contact']}", flat["area"], link)
        reminder_id = call_reminders(
            "upsert", REMINDERS_LIST, note["reminder_id"] or "", title, "\n".join(filter(None, details)), note["due"]
        )
    elif note["reminder_id"]:
        action = "complete" if note["state"] == "done" else "delete"
        reminder_id = call_reminders(action, REMINDERS_LIST, note["reminder_id"])
    else:
        return
    con.execute("UPDATE notes SET reminder_id = ? WHERE id = ?", (reminder_id or None, note_id))


def sync_open_reminders(con: sqlite3.Connection, flat_id: int | None = None) -> None:
    """Re-sync the open follow-ups of one flat, or of every flat, so their reminders carry current text and links."""
    sql, args = "SELECT id FROM notes WHERE state = 'open'", ()
    if flat_id is not None:
        sql, args = sql + " AND flat_id = ?", (flat_id,)
    for row in con.execute(sql, args).fetchall():
        sync_reminder(con, row["id"])


def media_urls(photo_dir: str) -> list[str]:
    """URLs of the photos and videos in a flat's folder, sorted by file name."""
    # Skip dotfiles: macOS writes ._IMG.jpg companions on exFAT external drives.
    names = sorted(
        p.name for p in (PHOTOS_DIR / photo_dir).glob("*")
        if p.suffix.lower() in PHOTO_EXTS | VIDEO_EXTS and not p.name.startswith(".")
    )
    return [f"/photos/{quote(photo_dir)}/{quote(n)}" for n in names]


def parse_coords(text: str) -> tuple[float, float] | None:
    """Pull (lat, lng) out of a full Google Maps URL or a pasted "lat, lng" pair."""
    text = unquote(text)  # ?q=23.02%2C72.57 encodes the comma
    for pattern in COORD_PATTERNS:
        for m in pattern.finditer(text):
            lat, lng = float(m[1]), float(m[2])
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def resolve_maps_link(text: str) -> tuple[float, float] | None:
    """Coordinates for a pasted Maps link, following a short link's redirects if needed."""
    coords = parse_coords(text)
    if coords or urlparse(text.strip()).hostname not in SHORT_LINK_HOSTS:
        return coords
    # Short links 302 to the full /maps/place/... URL; we only need the final URL, not the body.
    req = urllib.request.Request(text.strip(), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return parse_coords(resp.geturl())


def download_photo(url: str, target: Path) -> bool:
    """Save one listing photo at target plus the extension its type implies. False if skipped or failed."""
    parts = urlparse(url)
    # The URLs come from a web page, so fetch only from known listing image hosts, never an arbitrary one.
    if parts.scheme != "https" or not (parts.hostname or "").endswith(LISTING_PHOTO_HOSTS):
        return False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            ext = mimetypes.guess_extension(resp.headers.get_content_type())
            if ext not in PHOTO_EXTS:  # an error page or a format the gallery can't show
                return False
            target.with_suffix(ext).write_bytes(resp.read())
    except OSError:  # URLError, HTTPError and timeouts are all OSErrors
        return False
    return True


def google_key() -> str | None:
    """The Google Maps key from GOOGLE_MAPS_API_KEY or DATA_DIR/google-maps-key.txt.

    Read on every lookup, so dropping the file in needs no restart. Never logged or returned.
    """
    if key := os.environ.get("GOOGLE_MAPS_API_KEY", "").strip():
        return key
    path = DATA_DIR / "google-maps-key.txt"
    return (path.read_text().strip() or None) if path.exists() else None


def http_post(url: str, data: bytes, headers: dict) -> bytes:
    """POST and return the response body. The one network hop for nearby lookups, so tests swap it for a fake."""
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def google_post(url: str, body: dict, key: str, field_mask: str):
    """POST JSON to a Google Maps API and return the parsed reply. Any failure is a 502 carrying Google's message."""
    headers = {"X-Goog-Api-Key": key, "X-Goog-FieldMask": field_mask, "Content-Type": "application/json"}
    try:
        return json.loads(http_post(url, json.dumps(body).encode(), headers))
    except urllib.error.HTTPError as exc:  # Google explains a bad key, quota or request in the error body
        try:
            message = json.loads(exc.read())["error"]["message"]
        except (OSError, ValueError, LookupError, TypeError):
            message = str(exc)
        raise HTTPException(502, f"Google said: {message}")
    except (OSError, ValueError) as exc:  # network down, timeout, or a reply that isn't JSON
        raise HTTPException(502, f"Couldn't reach Google: {exc}")


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres, for ranking places by how close they really are."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def search_places(key: str, lat: float, lng: float, search: tuple) -> list[dict]:
    """Every result of one PLACE_SEARCHES entry whose name passes its skip words, with its distance from the pin."""
    kind, query, place_type, skip_words = search
    body = {
        "textQuery": query,
        "locationBias": {"circle": {"center": {"latitude": lat, "longitude": lng}, "radius": NEARBY_RADIUS_M}},
        "rankPreference": "DISTANCE",
        "pageSize": 20,  # the most Google gives, at no extra cost: skip words can reject the first several
    }
    if place_type:
        body |= {"includedType": place_type, "strictTypeFiltering": True}
    # places.id costs nothing extra: the display name already puts the search in the dearer price tier.
    places = google_post(PLACES_URL, body, key, "places.id,places.displayName,places.location").get("places", [])
    found = []
    for place in places:
        name = place.get("displayName", {}).get("text", "")
        if any(word in name.lower() for word in skip_words):
            continue
        p_lat, p_lng = place["location"]["latitude"], place["location"]["longitude"]
        found.append({"id": place["id"], "kind": kind, "name": name, "lat": p_lat, "lng": p_lng,
                      "straight_m": haversine_m(lat, lng, p_lat, p_lng)})
    return found


def load_highways() -> list[dict]:
    """Main roads around Ahmedabad as [{name, points: [[lat, lng], ...]}], [] if unavailable.

    "Main road" is OpenStreetMap's motorway, trunk, primary and secondary classes: what matters to the owner is
    the nearest big road, and city arteries like Satellite Road are only "secondary" there. The kind keeps its
    first name, "highway", in the database and API.
    Fetched once from OpenStreetMap's Overpass API into DATA_DIR/highways.json. Delete that file to refetch.
    """
    path = DATA_DIR / "highways.json"
    if path.exists():
        return json.loads(path.read_text())
    south, west, north, east = HIGHWAY_BBOX
    query = f'[out:json][timeout:60];way["highway"~"^(motorway|trunk|primary|secondary)$"]({south},{west},{north},{east});out tags geom;'
    ways = None
    for url in OVERPASS_URLS:
        try:
            reply = http_post(url, urlencode({"data": query}).encode(), {"User-Agent": "flat-tracker/1.0"})
            ways = json.loads(reply)["elements"]
            break
        except (OSError, ValueError, LookupError) as exc:
            print(f"Couldn't fetch main roads from {urlparse(url).hostname}: {exc}")
    if ways is None:  # nothing saved, so the next lookup tries again
        return []
    def label(tags: dict) -> str:
        """Name plus road number: a bare "ISKCON Flyover" doesn't say it's the SG Highway, "(NH147)" does."""
        name, ref = tags.get("name"), tags.get("ref")
        return f"{name} ({ref})" if name and ref else name or ref or "Unnamed main road"

    roads = [{"name": label(w.get("tags", {})), "points": [[g["lat"], g["lon"]] for g in w["geometry"]]}
             for w in ways if w.get("geometry")]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(roads))
    return roads


def nearest_highway(lat: float, lng: float, roads: list[dict]) -> dict | None:
    """The closest point on any main road segment to the pin, as a nearby row, or None with no roads.

    Projects onto a flat plane around the pin (x east, y north, metres). Within a city that is off by
    well under a metre per kilometre, plenty for "how far is the main road".
    """
    per_deg_lat = math.radians(1) * EARTH_RADIUS_M
    per_deg_lng = per_deg_lat * math.cos(math.radians(lat))
    best = None
    for road in roads:
        pts = [((p_lng - lng) * per_deg_lng, (p_lat - lat) * per_deg_lat) for p_lat, p_lng in road["points"]]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            dx, dy = bx - ax, by - ay
            seg = dx * dx + dy * dy
            # Fraction along the segment of the foot of the perpendicular from the pin (the origin), clamped to the ends.
            t = 0.0 if seg == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg))
            x, y = ax + t * dx, ay + t * dy
            dist = math.hypot(x, y)
            if best is None or dist < best["straight_m"]:
                best = {"kind": "highway", "name": road["name"], "lat": lat + y / per_deg_lat,
                        "lng": lng + x / per_deg_lng, "straight_m": dist}
    return best


def add_road_distances(key: str, lat: float, lng: float, rows: list[dict]) -> None:
    """Fill road_m/road_s on rows from one Google route matrix call. On failure rows keep straight-line only."""
    def waypoint(p_lat: float, p_lng: float) -> dict:
        """Routes API waypoint for a coordinate."""
        return {"waypoint": {"location": {"latLng": {"latitude": p_lat, "longitude": p_lng}}}}

    body = {"origins": [waypoint(lat, lng)], "destinations": [waypoint(r["lat"], r["lng"]) for r in rows],
            "travelMode": "DRIVE"}
    try:
        cells = google_post(ROUTES_URL, body, key, "destinationIndex,distanceMeters,duration,condition")
        for cell in cells:
            if cell.get("condition") != "ROUTE_EXISTS":
                continue
            row = rows[cell.get("destinationIndex", 0)]  # proto3 JSON drops fields that are 0
            row["road_m"] = cell.get("distanceMeters", 0)
            row["road_s"] = round(float(cell.get("duration", "0s").rstrip("s")))
    except (HTTPException, LookupError, ValueError, TypeError, AttributeError) as exc:
        print(f"Couldn't get road distances, keeping straight-line ones: {getattr(exc, 'detail', exc)}")


def lookup_nearby(lat: float, lng: float) -> tuple[list[dict], list[dict]]:
    """Nearest place of each kind to a pin, with straight-line and (when Google can route it) road distance,
    and every place the searches found, for the map's place dots.

    No key is a 400; a failed place search is a 502. Main roads and road distances are best effort.
    """
    key = google_key()
    if not key:
        raise HTTPException(400, f"No Google Maps key. Put it in {DATA_DIR / 'google-maps-key.txt'} "
                                 "or set GOOGLE_MAPS_API_KEY, then try again.")
    found = [place for search in PLACE_SEARCHES for place in search_places(key, lat, lng, search)]
    nearest = {}  # kind -> its closest place across that kind's searches
    for place in found:
        # Our own distance, not Google's order: a location bias ranks, it doesn't promise nearest-first or in range.
        if place["straight_m"] <= NEARBY_RADIUS_M and (
                place["kind"] not in nearest or place["straight_m"] < nearest[place["kind"]]["straight_m"]):
            nearest[place["kind"]] = place
    rows = [dict(place) for place in nearest.values()]  # copies: the road distances below belong to this pin only
    if highway := nearest_highway(lat, lng, load_highways()):
        rows.append(highway)
    for row in rows:
        row |= {"straight_m": round(row["straight_m"]), "road_m": None, "road_s": None}
    if rows:
        add_road_distances(key, lat, lng, rows)
    return rows, found


def refresh_nearby(flat_id: int) -> None:
    """Look up a flat's nearby places, replace its rows and save every place found.

    Network calls run outside db() so they hold no lock.
    """
    path = DB_PATH  # this flat's profile, even if the user switches while Google answers
    with db(path) as con:
        flat = fetch_flat(con, flat_id)
    if flat["lat"] is None or flat["lng"] is None:
        raise HTTPException(422, "Set the flat's pin first.")
    rows, found = lookup_nearby(flat["lat"], flat["lng"])
    fetched_at = now()  # one stamp for the whole lookup, so its rows expire together
    with db(path) as con:
        # Saved even if the pin moved meanwhile: the places exist wherever the flat is. Out-of-range results are
        # kept too, they still belong on the map. A place two searches found keeps the later search's kind.
        con.executemany(
            "INSERT OR REPLACE INTO places (id, kind, name, lat, lng, fetched_at) "
            "VALUES (:id, :kind, :name, :lat, :lng, :fetched_at)",
            [{**place, "fetched_at": fetched_at} for place in found],
        )
        now_flat = fetch_flat(con, flat_id)
        if (now_flat["lat"], now_flat["lng"]) != (flat["lat"], flat["lng"]):
            return  # the pin moved while we were asking Google; these rows describe the old spot
        con.execute("DELETE FROM nearby WHERE flat_id = ?", (flat_id,))
        con.executemany(
            "INSERT INTO nearby (flat_id, kind, name, lat, lng, straight_m, road_m, road_s, fetched_at) "
            "VALUES (:flat_id, :kind, :name, :lat, :lng, :straight_m, :road_m, :road_s, :fetched_at)",
            [{**row, "flat_id": flat_id, "fetched_at": fetched_at} for row in rows],
        )


def try_refresh_nearby(flat_id: int) -> None:
    """refresh_nearby after a flat is saved with a new pin. Best effort: saving a lead never fails because of Google."""
    try:
        refresh_nearby(flat_id)
    except Exception as exc:  # no key, Google down, anything: the lead is already saved
        print(f"Skipped nearby places for flat {flat_id}: {getattr(exc, 'detail', exc)}")


def group_nearby(rows) -> defaultdict:
    """nearby rows as {flat_id: {kind: {name, lat, lng, straight_m, road_m, road_s, fetched_at}}}; {} for none."""
    out = defaultdict(dict)
    for row in rows:
        out[row["flat_id"]][row["kind"]] = {f: row[f] for f in NEARBY_FIELDS}
    return out


app = FastAPI(title="Flat tracker")


@app.middleware("http")
async def same_profile(request, call_next):
    """Refuse calls from a tab still showing another profile, so a stale tab never edits a lead with the same id here.

    The UI sends its profile as X-Profile, URL-encoded since a name may not be Latin-1. Calls without it pass.
    """
    sent = request.headers.get("x-profile")
    if sent is not None and unquote(sent) != PROFILE:
        return JSONResponse({"detail": f"This tab shows the {unquote(sent)} profile, but the app has switched to "
                                       f"{PROFILE}. Reload the page."}, status_code=409)
    return await call_next(request)


@app.exception_handler(OSError)
def file_error(request, exc: OSError):
    """Show filesystem failures (say, a blocked folder move) in the UI instead of a bare 500."""
    return JSONResponse({"detail": f"File error, nothing was saved: {exc}"}, status_code=500)


@app.get("/")
def index():
    """Serve the single-page UI."""
    # no-cache: the browser re-checks on every load, so an update (or another checkout on this port) shows at once.
    # Without it Firefox may reuse a stale copy, which would also hide an updated import bookmark.
    return FileResponse(HERE / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/photos/{path:path}")
def photo(path: str):
    """A photo or video from the active profile's folder.

    A route rather than a static mount, which would stay pinned to the folder it started with. no-cache because two
    profiles can hold the same path, say ".../B-702 #1/a.jpg", and a cached copy would show the other profile's file.
    """
    file = (PHOTOS_DIR / path).resolve()
    if PHOTOS_DIR.resolve() not in file.parents or not file.is_file():  # no "../" out of the photos folder
        raise HTTPException(404, "Not found")
    return FileResponse(file, headers={"Cache-Control": "no-cache"})


@app.get("/api/profiles")
def list_profiles():
    """Every profile and the active one, for the header's switcher."""
    return {"active": PROFILE, "profiles": profile_names()}


@app.post("/api/profiles/active")
def switch_profile(body: ProfileIn):
    """Switch to a profile, creating it if new. No restart: every request after this one reads the new profile."""
    # Case-insensitive match, so "default" opens Default instead of a second folder that macOS would merge with it.
    name = {p.casefold(): p for p in profile_names()}.get(body.name.casefold(), body.name)
    use_profile(name)
    return list_profiles()


@app.patch("/api/profiles/{name}")
def rename_profile(name: str, body: ProfileIn):
    """Rename the active profile: its folder, its Reminders list, and the links in its open reminders.

    Active only, because the links are rewritten through the active profile's database and list. Default keeps
    its name: it's the profile the app falls back to, and it can't be deleted, so it can't be renamed away either.
    """
    new = body.name
    if name == DEFAULT_PROFILE:
        raise HTTPException(422, f"{DEFAULT_PROFILE} can't be renamed.")
    if name != PROFILE:
        raise HTTPException(409, f"Switch to {name} before renaming it.")
    # A clash ignores case, as macOS does; renaming "rental" to "Rental" is the one case-only clash allowed.
    if any(p != name and p.casefold() == new.casefold() for p in profile_names()):
        raise HTTPException(409, f"There is already a profile called {new}.")
    if new == name:
        return list_profiles()
    old_dir, new_dir = PROFILES_DIR / name, PROFILES_DIR / new
    old_dir.rename(new_dir)
    if REMINDERS_ON:
        try:
            call_reminders("rename-list", reminders_list(name), reminders_list(new))
        except HTTPException:
            new_dir.rename(old_dir)  # Reminders said no, so put the folder back and keep the old name
            raise
    use_profile(new)  # repoints the paths, the Reminders list and the active-profile file
    try:
        with db() as con:
            sync_open_reminders(con)  # their links name the profile
    except HTTPException as exc:
        raise HTTPException(502, f"Renamed to {new}, but some reminders still link to {name}: {exc.detail}")
    return list_profiles()


@app.delete("/api/profiles/{name}", status_code=204)
def delete_profile(name: str):
    """Delete a profile with its leads, photos and whole Reminders list, done items included. Default can't go.

    Reminders first, as in delete_flat, so a refusal keeps everything. Deleting the active profile switches to Default.
    """
    if name == DEFAULT_PROFILE:
        raise HTTPException(422, f"{DEFAULT_PROFILE} can't be deleted.")
    # Membership first: the name becomes a path below, and only real profile folders may reach rmtree.
    if name not in profile_names():
        raise HTTPException(404, "No such profile")
    if REMINDERS_ON:
        call_reminders("delete-list", reminders_list(name))
    if name == PROFILE:
        use_profile(DEFAULT_PROFILE)
    shutil.rmtree(PROFILES_DIR / name)


@app.get("/api/flats")
def list_flats():
    """All flats with their timelines (newest first) and media, soonest open follow-up first, none open last."""
    with db() as con:
        flats = [dict(r) for r in con.execute("SELECT * FROM flats")]
        notes = con.execute("SELECT * FROM notes ORDER BY id DESC").fetchall()
        nearby = group_nearby(con.execute("SELECT * FROM nearby"))  # one query for all flats
    by_flat = defaultdict(list)
    for n in notes:
        by_flat[n["flat_id"]].append(dict(n))
    flats = [attach_timeline(flat, by_flat[flat["id"]]) for flat in flats]
    for flat in flats:  # the map's hover card shows them; ponytail: one folder listing per flat, fine for hundreds
        flat["photos"] = media_urls(flat["photo_dir"])
        flat["nearby"] = nearby[flat["id"]]
    # Sorted here, not in SQL, because the next follow-up is derived from the timeline.
    flats.sort(key=lambda f: (f["next_follow_up"] is None, f["next_follow_up"] or "", f["id"]))
    return flats


@app.post("/api/flats", status_code=201)
def create_flat(flat: FlatCreate):
    """Add a lead and create its photo folder so it's ready to drop photos into."""
    fields = flat.model_dump(mode="json", exclude_none=True)  # unset status falls to the DB default
    fields["last_update"] = now()
    # Column names come from FlatCreate's declared fields, never raw input, so the f-string is safe.
    sql = f"INSERT INTO flats ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})"
    with db() as con:
        flat_id = con.execute(sql, list(fields.values())).lastrowid
        sync_photo_dir(con, fetch_flat(con, flat_id))
    if flat.lat is not None and flat.lng is not None:
        try_refresh_nearby(flat_id)  # after commit, so a slow Google never holds the write lock
    return get_flat(flat_id)


@app.get("/api/flats/{flat_id}")
def get_flat(flat_id: int):
    """One flat with its timeline (newest first), next open follow-up, and photo/video URLs."""
    with db() as con:
        flat = fetch_flat(con, flat_id)
        notes = con.execute("SELECT * FROM notes WHERE flat_id = ? ORDER BY id DESC", (flat_id,))
        attach_timeline(flat, [dict(n) for n in notes])
        flat["nearby"] = group_nearby(con.execute("SELECT * FROM nearby WHERE flat_id = ?", (flat_id,)))[flat_id]
    flat["photos_dir"] = str(PHOTOS_DIR / flat["photo_dir"])
    flat["photos"] = media_urls(flat["photo_dir"])
    return flat


@app.patch("/api/flats/{flat_id}")
def update_flat(flat_id: int, patch: FlatPatch):
    """Update the sent fields, re-file the photo folder, and log a status change on the timeline."""
    fields = patch.model_dump(mode="json", exclude_unset=True)
    with db() as con:
        old = fetch_flat(con, flat_id)
        if fields:
            fields["last_update"] = now()
            # Keys are FlatPatch's declared fields (pydantic drops unknown keys), so the f-string is safe.
            sets = ", ".join(f"{col} = ?" for col in fields)
            con.execute(f"UPDATE flats SET {sets} WHERE id = ?", [*fields.values(), flat_id])
            # Reminders before photos: a refused sync then rolls back with nothing moved on disk.
            if any(k in fields and fields[k] != old[k] for k in REMINDER_FIELDS):
                sync_open_reminders(con, flat_id)
            sync_photo_dir(con, fetch_flat(con, flat_id))
        pin_moved = any(k in fields and fields[k] != old[k] for k in ("lat", "lng"))
        if pin_moved:  # the old rows describe the old spot, so they go with this edit
            con.execute("DELETE FROM nearby WHERE flat_id = ?", (flat_id,))
        if fields.get("status", old["status"]) != old["status"]:
            add_note(con, flat_id, f"Status: {old['status']} → {fields['status']}")
    if pin_moved:
        try_refresh_nearby(flat_id)  # after commit, so a slow Google never holds the write lock
    return get_flat(flat_id)


@app.delete("/api/flats/{flat_id}", status_code=204)
def delete_flat(flat_id: int):
    """Delete a lead and everything it owns: its Reminders items, its rows and its photo folder.

    Notes and nearby rows go with the flat row (ON DELETE CASCADE). The places table stays: it has no link to a flat,
    and a place found from two flats is stored once. Same order as update_flat, Reminders then files, in one
    transaction, so a refused step keeps the lead. ponytail: deleted reminders and files can't come back on a later
    failure; the kept notes then hold ids of gone reminders, which the next sync treats as gone and recreates.
    """
    with db() as con:
        flat = fetch_flat(con, flat_id)
        if REMINDERS_LIST is not None:
            # Open and done follow-ups both keep their reminder id; cancelled ones already lost theirs.
            rows = con.execute("SELECT reminder_id FROM notes WHERE flat_id = ? AND reminder_id IS NOT NULL", (flat_id,))
            for row in rows.fetchall():
                call_reminders("delete", REMINDERS_LIST, row["reminder_id"])
        con.execute("DELETE FROM flats WHERE id = ?", (flat_id,))
        folder = PHOTOS_DIR / (flat["photo_dir"] or str(flat_id))  # flats from before the layout used photos/<id>
        # The path comes from the DB, so make sure it sits under PHOTOS_DIR before deleting a whole tree.
        if folder.is_dir() and PHOTOS_DIR.resolve() in folder.resolve().parents:
            shutil.rmtree(folder)
            prune_empty_parents(folder.parent)


@app.post("/api/flats/{flat_id}/notes")
def create_note(flat_id: int, note: NoteIn):
    """Add a note, or a follow-up when a due date is given, to a flat's timeline."""
    with db() as con:
        fetch_flat(con, flat_id)  # 404 for unknown flats instead of an FK error
        note_id = add_note(con, flat_id, note.body, note.due and note.due.isoformat())
        sync_reminder(con, note_id)
    return get_flat(flat_id)


@app.patch("/api/notes/{note_id}")
def update_note(note_id: int, patch: NotePatch):
    """Close a follow-up as done/cancelled, reopen it, or move its day. It stays on the timeline either way."""
    with db() as con:
        row = con.execute("SELECT flat_id, due FROM notes WHERE id = ?", (note_id,)).fetchone()
        if row is None or row["due"] is None:  # plain notes have no state or day to change
            raise HTTPException(404, "Follow-up not found")
        ts = now()
        if patch.state:
            con.execute(
                "UPDATE notes SET state = ?, closed_at = ? WHERE id = ?",
                (patch.state, None if patch.state == "open" else ts, note_id),
            )
        if patch.due:
            con.execute("UPDATE notes SET due = ? WHERE id = ?", (patch.due.isoformat(), note_id))
        con.execute("UPDATE flats SET last_update = ? WHERE id = ?", (ts, row["flat_id"]))
        # Reopening a cancelled one makes a fresh reminder, since the old was deleted; a new day moves the reminder.
        sync_reminder(con, note_id)
    return get_flat(row["flat_id"])


@app.post("/api/reminders/pull")
def pull_reminders():
    """Bring back what was changed by hand in Reminders: ticked off becomes done here, a moved day moves the due.

    Read-only on the Reminders side. A reminder deleted by hand is left alone; the next upsert recreates it.
    """
    if REMINDERS_LIST is None:
        return {"done": 0, "moved": 0}
    path = DB_PATH  # note ids repeat across profiles, so a switch during the osascript call must not redirect the writes
    with db(path) as con:
        rows = con.execute(
            "SELECT id, flat_id, due, reminder_id FROM notes WHERE state = 'open' AND reminder_id IS NOT NULL"
        ).fetchall()
    if not rows:
        return {"done": 0, "moved": 0}
    # One osascript call for all of them, made outside db() so a slow Reminders doesn't hold the write lock.
    remote = {r["id"]: r for r in json.loads(call_reminders("pull", REMINDERS_LIST, *(r["reminder_id"] for r in rows)))}
    done = moved = 0
    changed = set()
    ts = now()
    with db(path) as con:
        for row in rows:
            got = remote.get(row["reminder_id"], {})
            if not got.get("exists"):
                continue
            # "state = 'open'" again: the follow-up may have been closed here while osascript ran.
            if got.get("due") and got["due"] != row["due"]:
                if con.execute("UPDATE notes SET due = ? WHERE id = ? AND state = 'open'", (got["due"], row["id"])).rowcount:
                    moved += 1
                    changed.add(row["flat_id"])
            if got.get("completed"):
                if con.execute(
                    "UPDATE notes SET state = 'done', closed_at = ? WHERE id = ? AND state = 'open'", (ts, row["id"])
                ).rowcount:
                    done += 1
                    changed.add(row["flat_id"])
        con.executemany("UPDATE flats SET last_update = ? WHERE id = ?", [(ts, flat_id) for flat_id in changed])
    return {"done": done, "moved": moved}


@app.post("/api/flats/{flat_id}/nearby")
def update_nearby(flat_id: int):
    """Look up (or refresh) a flat's nearest hospital, park, derasar, mandir and main road, then return the flat."""
    refresh_nearby(flat_id)
    return get_flat(flat_id)


@app.get("/api/places")
def list_places():
    """Every place the lookups found so far, for the map's place dots."""
    with db() as con:
        return [dict(row) for row in con.execute("SELECT kind, name, lat, lng FROM places")]


@app.post("/api/flats/{flat_id}/open-folder")
def open_folder(flat_id: int):
    """Open the flat's photo folder in Finder so photos can be dragged in."""
    with db() as con:
        folder = PHOTOS_DIR / fetch_flat(con, flat_id)["photo_dir"]
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(folder)], check=False)
    return {"path": str(folder)}


@app.post("/api/flats/{flat_id}/import-photos")
def import_photos(flat_id: int, body: PhotoImport):
    """Download an imported listing's photos into the flat's folder. Best effort: a photo that fails is skipped."""
    with db() as con:
        folder = PHOTOS_DIR / fetch_flat(con, flat_id)["photo_dir"]
    folder.mkdir(parents=True, exist_ok=True)
    # Numbered names keep the listing's photo order, since the gallery sorts by file name.
    saved = sum(download_photo(url, folder / f"listing-{i:02d}") for i, url in enumerate(body.urls, 1))
    return {"saved": saved, "failed": len(body.urls) - saved}


@app.get("/api/resolve-maps-link")
def resolve(link: str):
    """Turn a pasted Maps link into coordinates for the editor form."""
    try:
        coords = resolve_maps_link(link)
    except OSError as exc:  # URLError, HTTPError and timeouts all subclass OSError
        raise HTTPException(502, f"Couldn't expand the short link: {exc}")
    if coords is None:
        raise HTTPException(422, "No coordinates in that link. Save, then click the map on the flat page.")
    return {"lat": coords[0], "lng": coords[1]}


if __name__ == "__main__":
    open_at_start()
    print(f"Data folder: {DATA_DIR}, profile: {PROFILE}")
    uvicorn.run(app, host="127.0.0.1", port=PORT)  # localhost only, never the LAN
