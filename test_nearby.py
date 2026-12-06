# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Self-check for nearby places: nearest pick, mandir/derasar filter, highway distance, road distances, pin moves,
saved places and the start-up clear-out of old Google data.

Run: uv run test_nearby.py    # Google and Overpass are faked, nothing leaves the machine
"""

import io
import json
import os
import tempfile
import urllib.error
from email.message import Message
from pathlib import Path

from fastapi import HTTPException

import app

PIN = (23.0, 72.5)
METRES_PER_DEG_LAT = 111194.93  # 2 * pi * 6371000 / 360

# What the fake Places search returns per text query. Order is deliberately not nearest-first.
PLACES = {
    "hospital": [
        {"id": "h-far", "displayName": {"text": "Far Hospital"}, "location": {"latitude": 23.02, "longitude": 72.5}},
        {"id": "h-near", "displayName": {"text": "Near Hospital"}, "location": {"latitude": 23.005, "longitude": 72.5}},
        {"id": "h-out", "displayName": {"text": "Out Of Range"}, "location": {"latitude": 23.0001, "longitude": 72.6}},
    ],
    "mandir": [
        {"id": "m-jain", "displayName": {"text": "Shri Mahavir JAIN Mandir"}, "location": {"latitude": 23.001, "longitude": 72.5}},
        {"id": "d-vasupujya", "displayName": {"text": "Vasupujya Derasar"}, "location": {"latitude": 23.002, "longitude": 72.5}},
        {"id": "m-hanuman", "displayName": {"text": "Hanuman Mandir"}, "location": {"latitude": 23.01, "longitude": 72.5}},
    ],
    # A Digambar temple is nearer but doesn't count; the upashray search's result counts but is farther.
    "Jain derasar": [
        {"id": "d-digambar", "displayName": {"text": "Shri 1008 Neminath Digambar Jain Temple"}, "location": {"latitude": 23.0005, "longitude": 72.5}},
        {"id": "d-vasupujya", "displayName": {"text": "Vasupujya Derasar"}, "location": {"latitude": 23.002, "longitude": 72.5}},
    ],
    "Jain upashray": [
        {"id": "d-upashray", "displayName": {"text": "Sthanakvasi Jain Upashray"}, "location": {"latitude": 23.004, "longitude": 72.5}},
    ],
    # "park" has no entry: Google leaves "places" out when nothing matched.
}
# Two OSM ways: one runs east-west 0.01 degrees north of the pin, the other is far away and has only a ref.
OVERPASS = {"elements": [
    {"tags": {"name": "SP Ring Road"}, "geometry": [{"lat": 23.01, "lon": 72.49}, {"lat": 23.01, "lon": 72.51}]},
    {"tags": {"ref": "NE1"}, "geometry": [{"lat": 23.1, "lon": 72.6}, {"lat": 23.12, "lon": 72.62}]},
    {"tags": {"name": "No geometry"}},
]}
# Destinations go hospital, mandir, derasar, highway (park found nothing). Index 0 arrives without
# destinationIndex, derasar with no distanceMeters (both mean 0), and mandir has no route.
MATRIX = [
    {"destinationIndex": 3, "distanceMeters": 1500, "duration": "200s", "condition": "ROUTE_EXISTS"},
    {"distanceMeters": 900, "duration": "120s", "condition": "ROUTE_EXISTS"},
    {"destinationIndex": 1, "condition": "ROUTE_NOT_FOUND"},
    {"destinationIndex": 2, "duration": "0s", "condition": "ROUTE_EXISTS"},
]


def http_error(message: str) -> urllib.error.HTTPError:
    """A Google-style error reply."""
    body = json.dumps({"error": {"code": 403, "message": message}}).encode()
    return urllib.error.HTTPError("https://google", 403, "Forbidden", Message(), io.BytesIO(body))


class FakeNet:
    """Stand-in for app.http_post: canned replies per host, a call log, and switches to make hosts fail."""

    def __init__(self):
        """Start with every host answering."""
        self.calls = []
        self.fail = set()  # hosts that answer with an error

    def __call__(self, url: str, data: bytes, headers: dict) -> bytes:
        """Answer one POST the way Google or Overpass would."""
        self.calls.append((url, data, headers))
        if url in app.OVERPASS_URLS:
            if "overpass" in self.fail:
                raise urllib.error.URLError("overpass down")
            return json.dumps(OVERPASS).encode()
        assert headers["X-Goog-Api-Key"] == "test-key", headers
        if url == app.PLACES_URL:
            if "places" in self.fail:
                raise http_error("API key not valid.")
            return json.dumps({"places": PLACES[q]} if (q := json.loads(data)["textQuery"]) in PLACES else {}).encode()
        assert url == app.ROUTES_URL, url
        if "routes" in self.fail:
            raise http_error("Routes API has not been enabled.")
        dests = len(json.loads(data)["destinations"])  # answer only for destinations actually asked about
        return json.dumps([c for c in MATRIX if c.get("destinationIndex", 0) < dests]).encode()

    def hosts(self) -> list[str]:
        """Which APIs were called, in order."""
        return [url.split("/")[2] for url, _, _ in self.calls]


def check_math() -> None:
    """Point-to-segment distance against hand-worked cases, independent of any fake."""
    road = [{"name": "R", "points": [[23.01, 72.49], [23.01, 72.51]]}]
    got = app.nearest_highway(*PIN, road)
    # The foot of the perpendicular is due north at (23.01, 72.5), 0.01 degrees of latitude away.
    assert abs(got["straight_m"] - 0.01 * METRES_PER_DEG_LAT) < 0.5, got
    assert abs(got["lat"] - 23.01) < 1e-9 and abs(got["lng"] - 72.5) < 1e-9, got
    # Past the segment's end the nearest point is the endpoint itself.
    got = app.nearest_highway(*PIN, [{"name": "R", "points": [[23.01, 72.51], [23.01, 72.52]]}])
    assert abs(got["lat"] - 23.01) < 1e-9 and abs(got["lng"] - 72.51) < 1e-9, got
    assert abs(got["straight_m"] - app.haversine_m(*PIN, 23.01, 72.51)) < 1, got
    assert app.nearest_highway(*PIN, []) is None


def main() -> None:
    """Walk a pinned flat through no key, a full lookup, Google failures and a pin move."""
    check_math()
    net = FakeNet()
    app.http_post = net
    os.environ.pop("GOOGLE_MAPS_API_KEY", None)  # the key file is what this test drives
    with tempfile.TemporaryDirectory() as tmp:
        app.DATA_DIR = Path(tmp)
        app.DB_PATH = Path(tmp) / "flats.db"
        app.PHOTOS_DIR = Path(tmp) / "photos"
        app.REMINDERS_LIST = None
        app.init()

        # No key: saving a pinned lead still works, and asking for nearby places explains where the key goes.
        flat = app.create_flat(app.FlatCreate(name="B-702", lat=PIN[0], lng=PIN[1]))
        assert flat["nearby"] == {} and net.calls == [], (flat["nearby"], net.calls)
        try:
            app.update_nearby(1)
            raise AssertionError("no key should be a 400")
        except HTTPException as exc:
            assert exc.status_code == 400 and "google-maps-key.txt" in exc.detail, exc.detail
        app.create_flat(app.FlatCreate(name="C-401"))  # no pin
        try:
            app.update_nearby(2)
            raise AssertionError("no pin should be a 422")
        except HTTPException as exc:
            assert exc.status_code == 422

        # With a key: one search per PLACE_SEARCHES entry (derasar has two), Overpass once, one route matrix.
        (Path(tmp) / "google-maps-key.txt").write_text(" test-key\n")
        nearby = app.update_nearby(1)["nearby"]
        assert net.hosts() == ["places.googleapis.com"] * 5 + ["overpass-api.de", "routes.googleapis.com"], net.hosts()
        searches = {json.loads(d)["textQuery"]: json.loads(d) for u, d, _ in net.calls if u == app.PLACES_URL}
        assert searches["mandir"]["includedType"] == "hindu_temple" and searches["mandir"]["strictTypeFiltering"]
        assert "includedType" not in searches["Jain derasar"], searches["Jain derasar"]
        assert searches["park"]["locationBias"]["circle"]["radius"] == app.NEARBY_RADIUS_M
        assert net.calls[0][2]["X-Goog-FieldMask"] == "places.id,places.displayName,places.location"

        assert set(nearby) == {"hospital", "mandir", "derasar", "highway"}, nearby  # park found nothing
        assert nearby["hospital"]["name"] == "Near Hospital", nearby["hospital"]  # nearest, not first
        assert nearby["mandir"]["name"] == "Hanuman Mandir", nearby["mandir"]  # Jain names filtered out
        assert nearby["derasar"]["name"] == "Vasupujya Derasar", nearby["derasar"]  # not Digambar, nearer than the upashray
        assert nearby["highway"]["name"] == "SP Ring Road" and nearby["highway"]["straight_m"] == 1112, nearby["highway"]
        assert nearby["hospital"]["straight_m"] == 556, nearby["hospital"]
        # Road distances land on the right kinds, including the cell without destinationIndex.
        assert (nearby["hospital"]["road_m"], nearby["hospital"]["road_s"]) == (900, 120), nearby["hospital"]
        assert (nearby["mandir"]["road_m"], nearby["mandir"]["road_s"]) == (None, None), nearby["mandir"]
        assert (nearby["derasar"]["road_m"], nearby["derasar"]["road_s"]) == (0, 0), nearby["derasar"]
        assert (nearby["highway"]["road_m"], nearby["highway"]["road_s"]) == (1500, 200), nearby["highway"]
        dests = json.loads(net.calls[-1][1])["destinations"]
        assert dests[3]["waypoint"]["location"]["latLng"] == {"latitude": nearby["highway"]["lat"],
                                                               "longitude": nearby["highway"]["lng"]}
        assert (Path(tmp) / "highways.json").exists()

        # Every result that passed the name check is saved once, whatever its distance: the out-of-range hospital
        # is in, the Digambar temple is out, and the derasar that two searches returned appears once, as a derasar.
        saved = {(p["kind"], p["name"]) for p in app.list_places()}
        assert saved == {("hospital", "Far Hospital"), ("hospital", "Near Hospital"), ("hospital", "Out Of Range"),
                         ("mandir", "Hanuman Mandir"), ("derasar", "Vasupujya Derasar"),
                         ("derasar", "Sthanakvasi Jain Upashray")}, saved
        assert len(app.list_places()) == len(saved) and set(app.list_places()[0]) == {"kind", "name", "lat", "lng"}

        # The list endpoint: same per-kind shape, {} for the flat without a pin.
        listed = {f["id"]: f["nearby"] for f in app.list_flats()}
        assert listed[1] == nearby and listed[2] == {}, listed
        assert all(set(v) == set(app.NEARBY_FIELDS) for v in listed[1].values()), listed[1]

        # A failed place search is a 502 with Google's words, and the old rows stay. Overpass isn't asked again.
        net.calls.clear()
        net.fail = {"places"}
        try:
            app.update_nearby(1)
            raise AssertionError("a Google error should be a 502")
        except HTTPException as exc:
            assert exc.status_code == 502 and "API key not valid." in exc.detail, exc.detail
        assert app.get_flat(1)["nearby"] == nearby
        assert "test-key" not in str(app.get_flat(1)), "the key must never come back in a reply"

        # A failed route matrix keeps straight-line distances only.
        net.fail = {"routes"}
        nearby = app.update_nearby(1)["nearby"]
        assert "overpass-api.de" not in net.hosts(), net.hosts()
        assert nearby["hospital"]["straight_m"] == 556 and nearby["hospital"]["road_m"] is None, nearby

        # Moving the pin clears the old rows in the same edit; with Google down the lead still saves, rows stay empty.
        net.fail = {"places"}
        moved = app.update_flat(1, app.FlatPatch(lat=23.03))
        assert moved["lat"] == 23.03 and moved["nearby"] == {}, moved["nearby"]
        app.update_flat(1, app.FlatPatch(name="B-703"))  # an edit that leaves the pin alone triggers no lookup
        # 1 failed search for the 502 check, 5 for the routes check, 1 failed refresh after the move, none since.
        assert net.hosts().count("places.googleapis.com") == 7, net.hosts()

        # Overpass down: the lookup carries on without a highway, and doesn't save an empty file.
        (Path(tmp) / "highways.json").unlink()
        net.fail = {"overpass"}
        nearby = app.update_nearby(1)["nearby"]
        assert "highway" not in nearby and "hospital" in nearby, nearby
        assert not (Path(tmp) / "highways.json").exists()

        # A restart clears Google data older than GOOGLE_KEEP_DAYS and keeps the rest.
        app.init()
        assert app.get_flat(1)["nearby"] == nearby and len(app.list_places()) == len(saved)
        old = (app.datetime.now() - app.timedelta(days=app.GOOGLE_KEEP_DAYS, minutes=1)).isoformat(timespec="seconds")
        with app.db() as con:
            con.execute("UPDATE nearby SET fetched_at = ? WHERE flat_id = 1", (old,))
            con.execute("UPDATE places SET fetched_at = ? WHERE name = 'Far Hospital'", (old,))
        app.init()
        assert app.get_flat(1)["nearby"] == {}, app.get_flat(1)["nearby"]
        assert {p["name"] for p in app.list_places()} == {name for _, name in saved} - {"Far Hospital"}
    print("ok, nearby places")


if __name__ == "__main__":
    main()
