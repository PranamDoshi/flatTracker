# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Self-check for follow-ups on the timeline: old columns migrate, the earliest open one leads, closing keeps history.

Run: uv run test_follow_ups.py
"""

import sqlite3
import tempfile
from datetime import date
from pathlib import Path

import app
from test_folders import OLD_SCHEMA


def main() -> None:
    """Migrate a flat that has a single-column follow-up, then add, close and reopen follow-ups."""
    with tempfile.TemporaryDirectory() as tmp:
        app.DB_PATH = Path(tmp) / "flats.db"
        app.PHOTOS_DIR = Path(tmp) / "photos"
        app.REMINDERS_LIST = None  # keep the real Reminders app out of it; test_reminders.py covers the sync
        with sqlite3.connect(app.DB_PATH) as con:
            con.execute(OLD_SCHEMA)
            con.execute("ALTER TABLE flats ADD COLUMN follow_up_label TEXT")  # the label arrived later
            con.execute("INSERT INTO flats (id, name, last_update, next_follow_up, follow_up_label) "
                        "VALUES (1, 'B-702', '2026-11-30T10:00:00', '2026-12-05', 'Call broker')")
            con.execute("INSERT INTO flats (id, name, last_update) VALUES (2, 'C-401', '2026-11-30T10:00:00')")

        app.init()
        cols = {r[1] for r in sqlite3.connect(app.DB_PATH).execute("PRAGMA table_info(flats)")}
        assert "next_follow_up" not in cols and "follow_up_label" not in cols, cols
        flat = app.get_flat(1)
        assert (flat["next_follow_up"], flat["follow_up_label"]) == ("2026-12-05", "Call broker"), flat
        assert flat["notes"][0]["state"] == "open"

        # An earlier follow-up takes the lead; a plain note doesn't count as one.
        app.create_note(1, app.NoteIn(body="Site visit", due=date(2026, 12, 2)))
        app.create_note(1, app.NoteIn(body="Seller wants 55 L"))
        flat = app.get_flat(1)
        assert (flat["next_follow_up"], flat["open_follow_ups"]) == ("2026-12-02", 2), flat

        # Closing it keeps it on the timeline and moves the next open one up.
        visit = next(n for n in flat["notes"] if n["body"] == "Site visit")
        flat = app.update_note(visit["id"], app.NotePatch(state="done"))
        assert flat["next_follow_up"] == "2026-12-05" and len(flat["notes"]) == 3
        assert next(n for n in flat["notes"] if n["id"] == visit["id"])["closed_at"]

        flat = app.update_note(visit["id"], app.NotePatch(state="open"))  # undo a mis-click
        assert flat["next_follow_up"] == "2026-12-02"

        # Flats with an open follow-up sort first; flat 2 has none.
        assert [f["id"] for f in app.list_flats()] == [1, 2]
    print("ok, follow-ups")


if __name__ == "__main__":
    main()
