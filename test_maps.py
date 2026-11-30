# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi>=0.115", "uvicorn>=0.30"]
# ///
"""Self-check for Google Maps link parsing. Run: uv run test_maps.py"""

from app import parse_coords

CASES = {
    # Place link: the dropped pin (!3d/!4d) wins over the viewport centre (@).
    "https://www.google.com/maps/place/Iscon/@23.0300,72.5000,17z/data=!3m1!4b1!4m6!3m5!1s0x0:0x0!8m2!3d23.0258!4d72.5073": (23.0258, 72.5073),
    "https://www.google.com/maps/@23.0225,72.5714,15z": (23.0225, 72.5714),
    "https://maps.google.com/?q=23.0225%2C72.5714": (23.0225, 72.5714),
    "https://www.google.com/maps/search/23.0225,+72.5714": (23.0225, 72.5714),
    "23.0225, 72.5714": (23.0225, 72.5714),  # right-click "copy coordinates"
    "https://example.com/@123.5,72.1": None,  # out-of-range lat must not match as 23.5
    "https://maps.app.goo.gl/AbCdEf123": None,  # short link: coordinates need the network
}

if __name__ == "__main__":
    for link, expected in CASES.items():
        assert parse_coords(link) == expected, (link, parse_coords(link))
    print(f"ok, {len(CASES)} links")
