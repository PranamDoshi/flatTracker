#!/usr/bin/env python3
"""Make a Flat Hunt profile holding the Bopal 2BHK leads from the broker sheet photos, through the running app's API.

Usage:  python3 misc/add_bopal_flats.py [profile name] [app url]
        defaults: profile "Bopal", app http://127.0.0.1:8765

Start the app first (./start.sh). Going through the API, not the database, means the app makes each flat's photo
folder and looks up its nearby places, same as adding the lead by hand. Stdlib only, so any python3 on macOS or
Linux runs it.
"""

import json
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

# Each society's pin, from its Google Maps place page (looked up 2026-12-08). Garden Paradise is the place Google
# calls "Garden Paradise by Satya Sai Developers": the sheet's "Satya Sai Garden Paradise" rows are the same complex.
PINS = {
    "Garden Paradise": (23.0450928, 72.4615639),
    "Dev 181": (23.0401301, 72.4678593),
    "Swapneel Elanza": (23.0250802, 72.4727368),
    "Avadh Elegance": (23.0381087, 72.4634108),
    "Mansi Enclave": (23.0347859, 72.4553406),
    "Ratnamani Panchmukhi Elegance": (23.0386538, 72.460469),
    "Nakshatra Residency": (23.031658, 72.4685094),
    "Padmavati Residency": (23.0384492, 72.4671774),
    "Vibrant Silver 2": (23.0347372, 72.4614973),
    "Panchshlok Apartment": (23.0378214, 72.4704718),
    "Shivmani Lakeview": (23.0392626, 72.4596924),
}

LOW_RISE, HIGH_RISE = "Low Rise Apartment", "High Rise Apartment"

# One row per sheet entry, duplicates across the photos dropped. Every row has a price, so none was skipped.
# (unit, floor, society, price in lakh, building, condition, property age, address as the sheet gives it)
# The unit is the lead's name; rows without one are named by floor. Age is None where the photo cut that column off.
FLATS = [
    ("L-304", "3", "Garden Paradise", 51.0, LOW_RISE, "Semi Furnished", "06-10 Years",
     "L-304, 3rd Floor, Satya Sai Garden Paradise, Near DPS School Road, Bopal"),
    ("E-104", "1", "Garden Paradise", 50.0, LOW_RISE, "Kitchen-Fix", "06-10 Years",
     "E-104, 1st Floor, Satya Sai Garden Paradise, Near DPS School Road, Bopal"),
    ("L-403", "4", "Garden Paradise", 51.0, LOW_RISE, "Unfurnished", "06-10 Years",
     "L 403, 4th Floor, Garden Paradise, Near DPS School Road, Bopal"),
    ("5th floor", "5", "Garden Paradise", 55.0, LOW_RISE, "Semi Furnished", "06-10 Years",
     "5th Floor, Garden Paradise, Near DPS School Road, Bopal"),
    ("2nd floor", "2", "Garden Paradise", 59.0, LOW_RISE, "Furnished", "06-10 Years",
     "2nd floor, Garden Paradise, Near DPS School Road, Bopal"),
    ("4th floor", "4", "Dev 181", 50.0, LOW_RISE, "Semi Furnished", "06-10 Years",
     "4th Floor, Dev 181, Near Sterling City, Bopal"),
    ("E-504", "5", "Dev 181", 57.0, LOW_RISE, "Fully Furnished", "06-10 Years",
     "E-504, 5th Floor, Dev 181, Near Sterling City, Bopal"),
    ("C-103", "1", "Dev 181", 60.0, LOW_RISE, "Semi Furnished", None,
     "C-103, 1st Floor, Dev 181, Near Sterling City, Bopal"),
    # Two rows for A-102 with different prices and conditions: kept as two leads, since the sheet lists both.
    ("A-102", "1", "Swapneel Elanza", 55.0, LOW_RISE, "Kitchen-Fix", "02-05 Years",
     "A-102, 1st Floor, Swapneel Elaanza, Sarkari Tubewell Road, Bopal"),
    ("A-102", "1", "Swapneel Elanza", 62.5, LOW_RISE, "Unfurnished", None,
     "A-102, 1st Floor, Swapneel Elanza, Sarkari Tubewell Rd, Bopal"),
    ("B-403", "4", "Avadh Elegance", 60.0, LOW_RISE, "Unfurnished", "06-10 Years",
     "B-403, 4th Floor, Avadh Elegance, Near Umiya Mata Temple, Bopal"),
    ("A-404", "4", "Avadh Elegance", 62.0, LOW_RISE, "Semi Furnished", "06-10 Years",
     "A-404, 4th Floor, Avadh Elegance, Near Umiya Mata Temple, Bopal"),
    ("B-201", "2", "Mansi Enclave", 60.0, LOW_RISE, "Semi Furnished", "06-10 Years",
     "B-201, 2nd Floor, Mansi Enclave, Opposite Akshar Luxuria, Bopal"),
    ("A-203", "2", "Mansi Enclave", 60.0, LOW_RISE, "Furnished", "02-05 Years",
     "A-203, 2nd Floor, Mansi Enclave, Opposite Akshar Luxuria, Bopal"),
    ("D-201", "2", "Mansi Enclave", 55.0, LOW_RISE, "Kitchen-Fix", None,
     "D-201, 2nd Floor, Mansi Enclave, Opposite Akshar Luxuria, Bopal"),
    ("305", "3", "Ratnamani Panchmukhi Elegance", 58.0, LOW_RISE, "Semi Furnished", "02-05 Years",
     "305, 3rd Floor, Ratnamani Panchmukhi Elegance, Near DPS School Road, Bopal"),
    ("A-402", "4", "Ratnamani Panchmukhi Elegance", 57.0, LOW_RISE, "Kitchen-Fix", "02-05 Years",
     "A 402, 4th Floor, Ratnamani Panchmukhi Elegance, Near DPS School Road, Bopal"),
    ("201", "2", "Ratnamani Panchmukhi Elegance", 56.0, LOW_RISE, "Unfurnished", None,
     "201, 2nd Floor, Ratnamani Panchmukhi Elegance, Near DPS School Road, Bopal"),
    ("101", "1", "Nakshatra Residency", 60.0, LOW_RISE, "Kitchen-Fix", "02-05 Years",
     "101, 1st Floor, Nakshatra Residency, Opposite Kalupur Bank, Bopal"),
    ("6th floor", "6", "Padmavati Residency", 50.0, LOW_RISE, "Fully Furnished", "06-10 Years",
     "6th Floor, Padmavati Residency, Near Sterling City, Opp. Pankhil Bungalow, Bopal"),
    ("101", "1", "Vibrant Silver 2", 56.0, LOW_RISE, "Kitchen-Fix", None,
     "101, 1st Floor, Vibrant Silver 2, Near Baleshwar Bungalows, Near Jain Derasar, ... (rest cut off in the photo)"),
    ("E-102", "1", "Panchshlok Apartment", 55.0, LOW_RISE, "Semi Furnished", None,
     "E-102, 1st Floor, Panchshlok Apartment, Near Shiv Ashish School, Sterling City, ... (rest cut off in the photo)"),
    ("Unit not given", None, "Shivmani Lakeview", 65.0, HIGH_RISE, "Unfurnished", None,
     "Shivmani Lakeview, Opp. Bopal Lake, Bopal"),
]


def call(base: str, method: str, path: str, body: dict | None = None, profile: str | None = None):
    """Send one JSON request to the app and return the decoded answer. Exits with the app's message on an error."""
    headers = {"Content-Type": "application/json"}
    if profile:  # the app answers 409 if someone switched profile mid-run, so no lead lands in the wrong one
        headers["X-Profile"] = quote(profile, safe="")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        # Long timeout: adding a pinned flat waits for its nearby-places lookup from Google.
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read() or "null")
    except urllib.error.HTTPError as exc:
        sys.exit(f"{method} {path} failed with {exc.code}: {exc.read().decode(errors='replace')}")
    except urllib.error.URLError as exc:
        sys.exit(f"Can't reach the app at {base} ({exc.reason}). Start it with ./start.sh and run this again.")


def maps_link(society: str) -> str:
    """A Google Maps link that opens the society's place page, so the lead doesn't show the "No Maps link" tag."""
    lat, lng = PINS[society]
    return f"https://www.google.com/maps/place/{quote(society + ', Bopal').replace('%20', '+')}/@{lat},{lng},17z"


def note_text(building: str, condition: str, age: str | None, address: str) -> str:
    """The sheet's details the flat has no field for, as one timeline note. Shows on the map's hover card."""
    facts = ", ".join(filter(None, [f"2BHK {building}", condition, age and f"{age} old"]))
    return f"From the broker sheet: {facts}.\nAddress: {address}"


def main() -> None:
    """Create the profile, switch the app to it, then add each flat with its pin and a note."""
    name = sys.argv[1] if len(sys.argv) > 1 else "Bopal"
    base = (sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8765").rstrip("/")

    existing = call(base, "GET", "/api/profiles")["profiles"]
    # Refuse to add to a profile that exists, so running this twice never doubles the leads.
    if name.casefold() in (p.casefold() for p in existing):
        sys.exit(f'Profile "{name}" already exists. Delete it in the app, or pass another name.')
    active = call(base, "POST", "/api/profiles/active", {"name": name})["active"]
    print(f'Switched the app to the new "{active}" profile. Adding {len(FLATS)} flats...')

    for i, (unit, floor, society, price, building, condition, age, address) in enumerate(FLATS, 1):
        lat, lng = PINS[society]
        flat = {
            "name": unit, "bhk": 2, "society": society, "area": "Bopal", "price_lakh": price, "floor": floor,
            "source": "Broker sheet", "maps_link": maps_link(society), "lat": lat, "lng": lng,
        }
        created = call(base, "POST", "/api/flats", {k: v for k, v in flat.items() if v is not None}, active)
        call(base, "POST", f"/api/flats/{created['id']}/notes",
             {"body": note_text(building, condition, age, address)}, active)
        print(f"  {i:2}/{len(FLATS)}  {society}, {unit}, {price:g} lakh")
    print("Done. Reload the app's tab to see them.")


if __name__ == "__main__":
    main()
