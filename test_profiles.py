# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30", "httpx2"]
# ///
"""Self-check for profiles: the old layout moves into Default, profiles keep apart, shared files stay shared,
and rename and delete carry the folder, the Reminders list and the reminder links along.

Run: uv run test_profiles.py
"""

import sqlite3
import tempfile
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app

CALLS: list[tuple] = []  # every faked Reminders call: (action, list name, ...)


def fake_reminders(*args: str) -> str:
    """Record the call; an upsert hands back a reminder id, list actions print nothing."""
    CALLS.append(args)
    return "rem-1" if args[0] == "upsert" else ""


def reminders_refuse(*args: str) -> str:
    """Play Reminders saying no, as call_reminders reports it."""
    raise HTTPException(502, "Reminders sync failed, nothing was saved: denied")


def refuses(call, status: int) -> None:
    """Assert that call() raises an HTTPException with this status."""
    try:
        call()
    except HTTPException as exc:
        assert exc.status_code == status, (exc.status_code, exc.detail)
        return
    raise AssertionError(f"expected a {status}")


def point_at(tmp: Path) -> None:
    """Aim every data path at a temp folder, starting from the single-profile layout, and fake Reminders."""
    app.DATA_DIR, app.PROFILES_DIR = tmp, tmp / "profiles"
    app.ACTIVE_PROFILE_FILE = tmp / "active-profile.txt"
    app.DB_PATH, app.PHOTOS_DIR = tmp / "flats.db", tmp / "photos"
    app.REMINDERS_ON, app.REMINDERS_LIST = False, None  # an old install with the sync off; use_profile turns it on
    app.call_reminders = fake_reminders


def migrate_and_switch(tmp: Path) -> None:
    """Migrate an old single-profile folder, add a second profile, switch back and forth, check what is shared."""
    # An old install: one flat with a photo and a synced follow-up, and the Google key next to them.
    app.init()
    flat = app.create_flat(app.FlatCreate(name="B-702", area="Bopal"))
    (app.PHOTOS_DIR / flat["photo_dir"] / "a.jpg").write_bytes(b"old")
    app.create_note(1, app.NoteIn(body="Call broker", due=date(2026, 12, 5)))
    with sqlite3.connect(app.DB_PATH) as con:
        con.execute("UPDATE notes SET reminder_id = 'rem-old'")  # its reminder still links without a profile
    (tmp / "google-maps-key.txt").write_text("test-key")
    app.REMINDERS_ON = True

    app.open_at_start()
    assert not app.move_into_profiles(), "a second start finds nothing left to move"
    default = tmp / "profiles" / "Default"
    assert (default / "flats.db").exists() and (default / "photos" / flat["photo_dir"] / "a.jpg").exists()
    assert not (tmp / "flats.db").exists() and not (tmp / "photos").exists()
    assert app.PROFILE == "Default" and app.REMINDERS_LIST == "Flat Hunt"
    # The first start rewrote the old reminder's link to name its profile.
    assert [(c[0], c[1], c[2]) for c in CALLS] == [("upsert", "Flat Hunt", "rem-old")], CALLS
    assert CALLS[0][4].endswith("/?profile=Default#/flat/1"), CALLS[0][4]
    assert [f["name"] for f in app.list_flats()] == ["B-702"]

    client = TestClient(app.app)
    url = app.get_flat(flat["id"])["photos"][0]  # "#1" arrives as %23, the route must decode it
    assert client.get(url).content == b"old"
    refuses(lambda: app.photo("../flats.db"), 404)

    # A new profile starts empty, files photos under its own folder and syncs to its own Reminders list.
    CALLS.clear()
    assert app.switch_profile(app.ProfileIn(name="Rental")) == {"active": "Rental", "profiles": ["Default", "Rental"]}
    assert app.list_flats() == []
    rental = app.create_flat(app.FlatCreate(name="A-101", area="Bopal"))
    assert Path(app.get_flat(rental["id"])["photos_dir"]).is_relative_to(tmp / "profiles" / "Rental" / "photos")
    app.create_note(rental["id"], app.NoteIn(body="Call owner", due=date(2026, 12, 10)))
    assert [c[1] for c in CALLS] == ["Flat Hunt (Rental)"], CALLS
    assert app.google_key() == "test-key"  # shared, found from any profile
    assert client.get(url).status_code == 404  # Default's photo isn't served while Rental is active

    # A tab still on Default is refused; one on Rental goes through. Names travel URL-encoded.
    assert client.get("/api/flats", headers={"X-Profile": "Default"}).status_code == 409
    assert client.get("/api/flats", headers={"X-Profile": "Rental"}).status_code == 200

    # Case-insensitive switch back: "default" is Default, not a new folder. The choice survives a restart.
    assert app.switch_profile(app.ProfileIn(name=" default "))["active"] == "Default"
    assert [f["name"] for f in app.list_flats()] == ["B-702"] and app.saved_profile() == "Default"
    app.switch_profile(app.ProfileIn(name="ઘર"))  # a Gujarati name works as a folder and a header
    assert client.get("/api/flats", headers={"X-Profile": "%E0%AA%98%E0%AA%B0"}).status_code == 200
    for bad in ("../x", ".hidden", "a/b", ""):
        try:
            app.ProfileIn(name=bad)
            raise AssertionError(f"accepted {bad!r} as a profile name")
        except ValidationError:
            pass


def rename_and_delete(tmp: Path) -> None:
    """Rename moves folder, list and links together; delete takes folder and list; Default can do neither."""
    name = app.ProfileIn
    app.switch_profile(name(name="Rental"))
    refuses(lambda: app.rename_profile("Default", name(name="Home")), 422)
    refuses(lambda: app.rename_profile("ઘર", name(name="Home")), 409)  # not the active profile
    refuses(lambda: app.rename_profile("Rental", name(name="default")), 409)  # clashes with Default, ignoring case

    # Reminders refusing the list rename leaves the folder and the name as they were.
    app.call_reminders = reminders_refuse
    refuses(lambda: app.rename_profile("Rental", name(name="Rent")), 502)
    assert app.profile_names() == ["Default", "Rental", "ઘર"] and app.PROFILE == "Rental"
    app.call_reminders = fake_reminders

    CALLS.clear()
    assert app.rename_profile("Rental", name(name="Rent")) == {"active": "Rent", "profiles": ["Default", "Rent", "ઘર"]}
    assert CALLS[0] == ("rename-list", "Flat Hunt (Rental)", "Flat Hunt (Rent)"), CALLS
    assert CALLS[1][:3] == ("upsert", "Flat Hunt (Rent)", "rem-1") and "/?profile=Rent#/flat/1" in CALLS[1][4], CALLS
    assert [f["name"] for f in app.list_flats()] == ["A-101"] and app.saved_profile() == "Rent"
    assert not (tmp / "profiles" / "Rental").exists()
    app.rename_profile("Rent", name(name="rent"))  # case only: allowed, it's the same profile
    assert app.PROFILE == "rent" and app.profile_names() == ["Default", "rent", "ઘર"]

    refuses(lambda: app.delete_profile("Default"), 422)
    refuses(lambda: app.delete_profile(".."), 404)  # only real profile folders reach rmtree
    CALLS.clear()
    app.delete_profile("rent")  # the active one: the app lands on Default
    assert CALLS == [("delete-list", "Flat Hunt (rent)")], CALLS
    assert app.PROFILE == "Default" and app.saved_profile() == "Default"
    app.delete_profile("ઘર")  # not active: Default stays
    assert app.profile_names() == ["Default"] and app.PROFILE == "Default"
    assert [f["name"] for f in app.list_flats()] == ["B-702"]


def main() -> None:
    """Run both checks against one temp folder."""
    with tempfile.TemporaryDirectory() as tmp:
        point_at(Path(tmp))
        migrate_and_switch(Path(tmp))
        rename_and_delete(Path(tmp))
    print("ok, profiles")


if __name__ == "__main__":
    main()
