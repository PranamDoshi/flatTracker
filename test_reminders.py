# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Self-check for the one-way Apple Reminders sync.

Run: uv run test_reminders.py          # fakes osascript, touches nothing outside a temp folder
     uv run test_reminders.py --live   # also drives the real Reminders app in a throwaway list, then deletes it
"""

import json
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from pydantic import ValidationError

import app

LIVE_LIST = "Flat Hunt self-check"


def follow_up(body: str) -> dict:
    """The timeline entry with this body on flat 1."""
    return next(n for n in app.get_flat(1)["notes"] if n["body"] == body)


def stubbed() -> None:
    """Each follow-up change sends the right call and keeps reminder_id in step; a refused sync saves nothing."""
    calls = []

    def fake_reminders(action, _list, reminder_id, *rest):
        """Record the call; a title starting "FAIL" plays Reminders refusing."""
        calls.append((action, reminder_id, *rest))
        if rest and rest[0].startswith("FAIL"):
            raise HTTPException(502, "Reminders sync failed, nothing was saved: denied")
        return "" if action == "delete" else reminder_id or f"rem-{len(calls)}"

    app.call_reminders = fake_reminders
    app.REMINDERS_LIST = "Flat Hunt"  # on even off macOS, since nothing real runs
    with tempfile.TemporaryDirectory() as tmp:
        app.DB_PATH = Path(tmp) / "flats.db"
        app.PHOTOS_DIR = Path(tmp) / "photos"
        app.init()
        app.create_flat(app.FlatCreate(name="B-702", society="Shivalik Skyz", area="Bopal", contact="98250 12345"))

        app.create_note(1, app.NoteIn(body="Call broker", due=date(2026, 12, 5)))
        app.create_note(1, app.NoteIn(body="Seller wants 55 L"))  # a plain note never reaches Reminders
        assert calls == [("upsert", "", "Call broker (B-702, Shivalik Skyz)",
                          "Contact: 98250 12345\nBopal\nhttp://127.0.0.1:8765/?profile=Default#/flat/1", "2026-12-05")], calls
        assert follow_up("Call broker")["reminder_id"] == "rem-1"

        app.update_flat(1, app.FlatPatch(contact="98250 99999", price_lakh=58))
        assert calls[-1][:2] == ("upsert", "rem-1") and "98250 99999" in calls[-1][3], calls[-1]
        app.update_flat(1, app.FlatPatch(price_lakh=60))  # not on the reminder, so no call
        assert len(calls) == 2, calls

        note_id = follow_up("Call broker")["id"]
        app.update_note(note_id, app.NotePatch(state="done"))
        assert calls[-1] == ("complete", "rem-1") and follow_up("Call broker")["reminder_id"] == "rem-1"
        app.update_flat(1, app.FlatPatch(contact="none"))  # only open follow-ups follow contact edits
        assert len(calls) == 3, calls

        app.update_note(note_id, app.NotePatch(state="open"))  # reopen from done: same reminder, unticked
        assert calls[-1][:2] == ("upsert", "rem-1")
        app.update_note(note_id, app.NotePatch(state="cancelled"))
        assert calls[-1] == ("delete", "rem-1") and follow_up("Call broker")["reminder_id"] is None
        app.update_note(note_id, app.NotePatch(state="open"))  # reopen from cancelled: a fresh reminder
        assert calls[-1][:2] == ("upsert", "") and follow_up("Call broker")["reminder_id"] == "rem-6"

        # Reminders refusing rolls the follow-up back instead of saving it unsynced.
        try:
            app.create_note(1, app.NoteIn(body="FAIL visit", due=date(2026, 12, 6)))
            raise AssertionError("a refused sync should raise")
        except HTTPException as exc:
            assert exc.status_code == 502
        assert not any(n["body"] == "FAIL visit" for n in app.get_flat(1)["notes"])

        # A follow-up with no reminder yet (e.g. migrated) gets one on the next start.
        with sqlite3.connect(app.DB_PATH) as con:
            con.execute("INSERT INTO notes (flat_id, created_at, body, due, state) "
                        "VALUES (1, '2026-11-30T10:00:00', 'Old one', '2026-12-09', 'open')")
        app.init()
        assert calls[-1][:3] == ("upsert", "", "Old one (B-702, Shivalik Skyz)") and follow_up("Old one")["reminder_id"]

        # Deleting the flat deletes its reminders, its rows and its photo folder, and prunes the emptied parents.
        # A second flat in the same area keeps its folder, and a refused reminder delete keeps everything.
        other = app.create_flat(app.FlatCreate(name="C-401", society="Gala Haven", area="Bopal"))
        flat = app.get_flat(1)
        folder = app.PHOTOS_DIR / flat["photo_dir"]
        (folder / "a.jpg").write_bytes(b"x")
        reminder_ids = {n["reminder_id"] for n in flat["notes"] if n["reminder_id"]}
        assert len(reminder_ids) == 2, reminder_ids  # "Call broker" and "Old one"
        def refuse(*_):
            """Play Reminders refusing every call."""
            raise HTTPException(502, "denied")

        app.call_reminders = refuse
        try:
            app.delete_flat(1)
            raise AssertionError("a refused reminder delete should raise")
        except HTTPException:
            assert app.get_flat(1) and (folder / "a.jpg").exists()
        app.call_reminders = fake_reminders
        app.delete_flat(1)
        assert {c[1] for c in calls[-2:]} == reminder_ids and all(c[0] == "delete" for c in calls[-2:]), calls[-2:]
        with sqlite3.connect(app.DB_PATH) as con:
            for table in ("flats", "notes", "nearby"):
                assert not con.execute(f"SELECT 1 FROM {table} WHERE {'id' if table == 'flats' else 'flat_id'} = 1").fetchone(), table
        assert not folder.parent.exists(), "the emptied society folder should be pruned"
        assert (app.PHOTOS_DIR / other["photo_dir"]).is_dir()
        try:
            app.delete_flat(1)
            raise AssertionError("deleting a gone flat should 404")
        except HTTPException as exc:
            assert exc.status_code == 404
    print("ok, reminders (stubbed)")


def reschedule_and_pull() -> None:
    """A new day moves the reminder; a pull brings back ticks and moved days, leaves deleted ones, and pushes nothing."""
    calls = []
    remote = {}  # what Reminders holds, by reminder id; ids missing here read as deleted by hand

    def fake_reminders(action, _list, *rest):
        """Record the call; pull answers from remote the way REMINDER_JXA's pull prints it."""
        calls.append((action, *rest))
        if action == "pull":
            return json.dumps([{"id": rid, **remote.get(rid, {"exists": False})} for rid in rest])
        return rest[0] or f"rem-{len(calls)}"

    app.call_reminders = fake_reminders
    app.REMINDERS_LIST = "Flat Hunt"
    with tempfile.TemporaryDirectory() as tmp:
        app.DB_PATH = Path(tmp) / "flats.db"
        app.PHOTOS_DIR = Path(tmp) / "photos"
        app.init()
        app.create_flat(app.FlatCreate(name="B-702"))
        for body, day in (("Ticked", 5), ("Moved", 6), ("Deleted", 7), ("Same", 8), ("Closed", 9)):
            app.create_note(1, app.NoteIn(body=body, due=date(2026, 12, day)))
        app.create_note(1, app.NoteIn(body="Plain note"))
        app.update_note(follow_up("Closed")["id"], app.NotePatch(state="done"))
        ids = {n["body"]: n["reminder_id"] for n in app.get_flat(1)["notes"]}

        # Reschedule: the row moves and the same reminder is upserted with the new day.
        flat = app.update_note(follow_up("Same")["id"], app.NotePatch(due=date(2026, 12, 12)))
        assert follow_up("Same")["due"] == "2026-12-12" and follow_up("Same")["state"] == "open"
        assert calls[-1][0] == "upsert" and calls[-1][1] == ids["Same"] and calls[-1][-1] == "2026-12-12", calls[-1]
        assert flat["last_update"] >= follow_up("Same")["created_at"]
        try:
            app.NotePatch()
            raise AssertionError("an empty patch should not validate")
        except ValidationError:
            pass
        try:
            app.update_note(follow_up("Plain note")["id"], app.NotePatch(due=date(2026, 12, 1)))
            raise AssertionError("a plain note has no day to move")
        except HTTPException as exc:
            assert exc.status_code == 404

        # Pull: one call with every open follow-up's reminder, nothing sent back.
        remote.update({
            ids["Ticked"]: {"exists": True, "completed": True, "due": "2026-12-05"},
            ids["Moved"]: {"exists": True, "completed": False, "due": "2026-12-10"},
            ids["Same"]: {"exists": True, "completed": False, "due": "2026-12-12"},
            ids["Closed"]: {"exists": True, "completed": False, "due": "2026-12-01"},  # closed here: not asked about
        })
        before = len(calls)
        assert app.pull_reminders() == {"done": 1, "moved": 1}
        assert len(calls) == before + 1 and calls[-1][0] == "pull", calls[before:]
        assert sorted(calls[-1][1:]) == sorted(ids[b] for b in ("Ticked", "Moved", "Deleted", "Same")), calls[-1]
        assert follow_up("Ticked")["state"] == "done" and follow_up("Ticked")["closed_at"]
        assert follow_up("Moved")["due"] == "2026-12-10" and follow_up("Moved")["state"] == "open"
        deleted = follow_up("Deleted")
        assert (deleted["state"], deleted["due"], deleted["reminder_id"]) == ("open", "2026-12-07", ids["Deleted"])
        assert follow_up("Closed")["due"] == "2026-12-09"

        # Syncing off: zeros, and osascript is never reached.
        app.REMINDERS_LIST = None
        before = len(calls)
        assert app.pull_reminders() == {"done": 0, "moved": 0} and len(calls) == before
    print("ok, reschedule and pull (stubbed)")


def jxa(script: str) -> str:
    """Run a JXA snippet against Reminders; the live check uses it to act like a person and to read results back."""
    return subprocess.run(["osascript", "-l", "JavaScript", "-e", script],
                          capture_output=True, text=True, check=True).stdout.strip()


def list_names() -> list[str]:
    """Every list in Reminders, by name."""
    return json.loads(jxa("JSON.stringify(Application('Reminders').lists.name())"))


def read_back(rid: str) -> dict:
    """The reminder's title, notes, completion, and due/alert as [y, m, d, h, min] in local time.

    No allday field: scripting reports one even for timed reminders, so it tells you nothing.
    """
    return json.loads(jxa(f"""
        const r = Application('Reminders').reminders.byId({json.dumps(rid)});
        const f = (d) => d && [d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes()];
        JSON.stringify({{name: r.name(), body: r.body(), done: r.completed(), due: f(r.dueDate()),
                         alert: f(r.remindMeDate())}})"""))


def live() -> None:
    """Real Reminders: create all-day, move it, add a time by hand, move again (time must survive), tick off, delete.

    Then the whole-list actions a profile rename and delete use: rename the list, delete it, and no-op once it's gone.
    """
    renamed = f"{LIVE_LIST} renamed"
    try:
        rid = app.call_reminders("upsert", LIVE_LIST, "", "Call broker (B-702)", "Contact: 1", "2026-12-05")
        got = read_back(rid)
        assert got["due"] == [2026, 12, 5, 0, 0] and got["name"] == "Call broker (B-702)", got
        app.call_reminders("upsert", LIVE_LIST, rid, "Call broker (B-702)", "Contact: 1", "2026-12-06")
        assert read_back(rid)["due"] == [2026, 12, 6, 0, 0], "an all-day reminder moves and stays all-day"

        # What you'd do by hand in Reminders: give it a 15:30 time (the alert follows the due time).
        jxa(f"Application('Reminders').reminders.byId({json.dumps(rid)}).dueDate = new Date(2026, 11, 6, 15, 30);")
        app.call_reminders("upsert", LIVE_LIST, rid, "Call broker (B-702, Skyz)", "Contact: 2", "2026-12-07")
        got = read_back(rid)
        assert got["due"] == [2026, 12, 7, 15, 30] and got["alert"] == [2026, 12, 7, 15, 30], got
        assert (got["name"], got["body"]) == ("Call broker (B-702, Skyz)", "Contact: 2"), got

        app.call_reminders("upsert", LIVE_LIST, rid, "Call broker (B-702, Skyz)", "Contact: 2", "2026-12-07")
        assert read_back(rid)["due"] == [2026, 12, 7, 15, 30], "a same-day sync must leave the time alone"

        assert app.call_reminders("complete", LIVE_LIST, rid) == rid and read_back(rid)["done"] is True
        assert app.call_reminders("delete", LIVE_LIST, rid) == ""
        assert app.call_reminders("complete", LIVE_LIST, rid) == "", "a deleted reminder reads as gone"

        app.call_reminders("rename-list", LIVE_LIST, renamed)
        assert renamed in list_names() and LIVE_LIST not in list_names()
        app.call_reminders("delete-list", renamed)
        assert renamed not in list_names()
        assert app.call_reminders("delete-list", renamed) == "", "a missing list is a no-op"
    finally:
        for name in (LIVE_LIST, renamed):  # whichever the run left behind; delete-list skips a missing one
            try:
                app.call_reminders("delete-list", name)
            except HTTPException as exc:
                print(f"Delete the '{name}' list in Reminders by hand: {exc.detail}")
    print("ok, reminders (live)")


if __name__ == "__main__":
    real_call = app.call_reminders  # stubbed() swaps it out; live() needs the real one
    stubbed()
    reschedule_and_pull()
    if "--live" in sys.argv:
        app.call_reminders = real_call
        live()
