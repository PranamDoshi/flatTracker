# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Self-check for the photo folder layout: old folders migrate, folders follow edits, nothing is lost.

Run: uv run test_folders.py
"""

import sqlite3
import tempfile
from pathlib import Path

import app

# The flats table as the first version created it: no society, no photo_dir.
OLD_SCHEMA = """CREATE TABLE flats (id INTEGER PRIMARY KEY, name TEXT NOT NULL, bhk REAL, area TEXT,
    price_lakh REAL, carpet_sqft INTEGER, floor TEXT, source TEXT, contact TEXT, maps_link TEXT, lat REAL,
    lng REAL, status TEXT NOT NULL DEFAULT 'New', last_update TEXT NOT NULL, next_follow_up TEXT)"""


def photo(flat_id: int) -> Path:
    """Where flat_id's test photo should be right now, per the DB."""
    return app.PHOTOS_DIR / app.get_flat(flat_id)["photo_dir"] / "a.jpg"


def main() -> None:
    """Walk one old-layout flat through migration and edits, checking its photo each step."""
    with tempfile.TemporaryDirectory() as tmp:
        app.DB_PATH = Path(tmp) / "flats.db"
        app.PHOTOS_DIR = Path(tmp) / "photos"
        (app.PHOTOS_DIR / "1").mkdir(parents=True)
        (app.PHOTOS_DIR / "1" / "a.jpg").write_bytes(b"x")
        with sqlite3.connect(app.DB_PATH) as con:
            con.execute(OLD_SCHEMA)
            con.execute("INSERT INTO flats (id, name, area, price_lakh, source, last_update) "
                        "VALUES (1, 'B-702', 'bopal', 52, 'Broker (WhatsApp)', '2026-11-30T10:00:00')")

        app.init()  # adds the new columns and moves photos/1 into the layout
        assert photo(1) == app.PHOTOS_DIR / "Broker (WhatsApp)/50-55 L/bopal/No society/B-702 #1/a.jpg", photo(1)
        assert photo(1).exists() and not (app.PHOTOS_DIR / "1").exists()

        app.update_flat(1, app.FlatPatch(price_lakh=58, society="Shivalik/Skyz"))  # "/" can't be in a folder name
        assert photo(1) == app.PHOTOS_DIR / "Broker (WhatsApp)/55-60 L/bopal/Shivalik-Skyz/B-702 #1/a.jpg", photo(1)
        assert photo(1).exists()
        assert not (app.PHOTOS_DIR / "Broker (WhatsApp)/50-55 L").exists(), "empty old branch should be pruned"

        app.update_flat(1, app.FlatPatch(area="Bopal"))  # case-only ancestor change: macOS folder casing updates too
        assert photo(1).exists()
        assert "Bopal" in [p.name for p in (app.PHOTOS_DIR / "Broker (WhatsApp)/55-60 L").iterdir()]
        assert app.get_flat(1)["photos"] == ["/photos/Broker%20%28WhatsApp%29/55-60%20L/Bopal/Shivalik-Skyz/B-702%20%231/a.jpg"]

        # Videos are listed next to photos; other files and macOS ._ companions are not. The map gets the same list.
        for name in ("walk.MOV", "brochure.pdf", "._walk.MOV", ".DS_Store"):
            (photo(1).parent / name).write_bytes(b"x")
        assert [u.rsplit("/", 1)[1] for u in app.get_flat(1)["photos"]] == ["a.jpg", "walk.MOV"]
        assert app.list_flats()[0]["photos"] == app.get_flat(1)["photos"]

        # Changing apartment name, society, and area moves all photos & videos and deletes the old branch (even with .DS_Store).
        old_branch = app.PHOTOS_DIR / "Broker (WhatsApp)/55-60 L/Bopal"
        (old_branch / ".DS_Store").write_bytes(b"x")
        app.update_flat(1, app.FlatPatch(name="A-101", society="Gala Haven", area="South Bopal"))
        new_folder = app.PHOTOS_DIR / "Broker (WhatsApp)/55-60 L/South Bopal/Gala Haven/A-101 #1"
        assert (new_folder / "a.jpg").exists() and (new_folder / "walk.MOV").exists()
        assert not old_branch.exists(), "old area/society/flat branch should be deleted after moving"
        assert app.get_flat(1)["photo_dir"] == "Broker (WhatsApp)/55-60 L/South Bopal/Gala Haven/A-101 #1"

        new = app.create_flat(app.FlatCreate(name="C-401"))
        assert new["photo_dir"] == "No source/No price/No area/No society/C-401 #2", new["photo_dir"]
        assert Path(new["photos_dir"]).is_dir()
    print("ok, folder layout")


if __name__ == "__main__":
    main()
