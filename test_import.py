# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Self-check for listing imports: the source link saves, and CDN photos save in listing order while anything else is skipped.

Run: uv run test_import.py
"""

import io
import tempfile
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import app

CDN = "https://is1-2.housingcdn.com/01c16c28/abc/v0/original"


def fake_urlopen(req: urllib.request.Request, timeout: float) -> io.BytesIO:
    """Stand-in for the network: a JPEG for most URLs, an HTML page or a network error for the rest."""
    url = req.full_url
    if "offline" in url:
        raise urllib.error.URLError("network down")
    resp = io.BytesIO(b"<html>" if "page" in url else b"jpeg bytes")
    resp.headers = Message()
    resp.headers["Content-Type"] = "text/html" if "page" in url else "image/jpeg"
    return resp


def main() -> None:
    """Import six URLs into a new flat and check that only the two good CDN photos land, in order."""
    urllib.request.urlopen = fake_urlopen
    with tempfile.TemporaryDirectory() as tmp:
        app.DB_PATH = Path(tmp) / "flats.db"
        app.PHOTOS_DIR = Path(tmp) / "photos"
        app.init()
        listing = "https://housing.com/buy-1062-sqft-2-bhk-apartment-in-satellite-for-rs-5800000-rid-20496600"
        flat = app.create_flat(app.FlatCreate(name="Shivanand 4th floor", source_url=listing))
        assert app.get_flat(flat["id"])["source_url"] == listing
        urls = [
            f"{CDN}/hall.jpg",
            "https://example.com/hall.jpg",  # not the CDN
            "https://is1-2.housingcdn.com.example.com/x.jpg",  # only looks like it
            f"{CDN.replace('https', 'http')}/hall.jpg",  # not https
            f"{CDN}/offline.jpg",  # network error
            f"{CDN}/page",  # not a photo
            f"{CDN}/bedroom.jpg",
        ]
        result = app.import_photos(flat["id"], app.PhotoImport(urls=urls))
        assert result == {"saved": 2, "failed": 5}, result
        names = [u.rsplit("/", 1)[1] for u in app.get_flat(flat["id"])["photos"]]
        assert names == ["listing-01.jpg", "listing-07.jpg"], names
    print("ok, listing photo import")


if __name__ == "__main__":
    main()
