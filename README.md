# Flat tracker

A local web app for tracking flat leads while house hunting in Ahmedabad. It's one FastAPI file, one HTML page and a SQLite database, with photos kept in plain folders on disk. I built it with Claude Code in about 80 minutes on 30 Nov 2026.

## How it was built

| What | Count |
|---|---|
| Claude Code sessions | 2, partly in parallel |
| Cost | $15.75 |
| Tokens | 27.25M |
| Turns, prompts I typed | 13 |
| Model calls | 149 |
| Tool calls | 210 |
| Subagents | 0 |
| Context compactions | 1 |
| Wall-clock time | 82 min |
| Time waiting on the model | 46 min |
| Lines added / removed | 1,640 / 231 |
| Model | Claude Opus 5.5 |

- Tokens split into 26.34M cache reads, 0.56M cache writes, 42K fresh input and 310K output, 164K of which was thinking. Every model call re-sends the conversation so far, and that's why cache reads swamp everything else.
- Cost is Claude Code's own per-session counter at API list prices. A subscription plan bills differently.
- 63 of the tool calls went to Chrome DevTools. Claude opened the running app, took screenshots and hovered over map pins to check its own UI changes.
- The main session ran 82 minutes. The second one, which added the Apple Reminders sync, ran for 21 minutes inside that window.
- Not counted: a one-off $0.07 SDK call that reformatted a prompt, and the session that wrote this README.

## Features

### Follow-up table

The home page (`#/`) lists every lead, soonest open follow-up first, with overdue rows in red. The "Show" menu filters by status. The default hides Rejected leads, and Shortlisted doubles as a wishlist.

### Map

`#/map` puts every pinned lead on an OpenStreetMap map through Leaflet, so there's no API key to manage.

- Flats within 25 m of each other share one pin, a pill with a coloured dot per flat.
- "Colour by" switches the dots between status, price, carpet area, full build area, BHK, rate per sq ft and carpet as a % of full build. A legend follows the choice.
- Hovering a pin opens a card for the whole building: each flat's facts, next follow-up, photos, videos and notes. The card stays open while the mouse is on it.
- A counter shows how many leads have no pin yet.

### Flat page

`#/flat/<id>` shows everything about one lead.

- Facts, including two computed ones: carpet as a % of full build, and rate per sq ft of full build.
- A status menu (New, Visited, Shortlisted, Rejected). Each change is logged on the timeline.
- A mini map. Click it to set the pin, or to move it after a confirm.
- A gallery of the flat's photos and videos, plus an "Open folder" button that opens the folder in Finder so you can drag files in.
- Click a photo or video, here or in a map card, to open it in a full-window viewer. The arrow keys or the on-screen arrows step through that flat's gallery, and Esc closes it. Cmd-click still opens the file in a new tab.

### Adding and editing leads

- Paste a Google Maps link or a "lat, lng" pair and the pin fills in. Full links, `?q=` links, right-click "copy coordinates" and `maps.app.goo.gl` short links all work. The server follows short links to read the coordinates.
- Source link holds the listing, chat or page a lead came from. On the flat page, Source turns into a link to it.
- Society, area and source suggest values you've already typed. These fields name the photo folders, so a typo would otherwise start a new folder branch.

### Importing a listing

"Import listing" fills the add dialog from a listing page. Only housing.com is supported so far.

1. Paste the listing link, or the housing.com app's share link, and click "Open listing". It opens in a new tab.
2. On that tab, click the "Send to Flat tracker" bookmark. Drag it from the import dialog to your bookmarks bar the first time, and again after an update that changes the import.
3. A new tab of this app opens with society, area, BHK, price, carpet, full build, floor, contact, the pin, a Google Maps link built from the pin, and the listing as the source link. Name stays blank because listings don't give the unit. Review and Save.

Save also downloads the listing's photos into the flat's folder. That's only the photos the page itself carries, usually the first few, not the whole gallery. A photo that fails to download is skipped and the lead still saves.

The bookmark exists because housing.com blocks requests from our server, so the page has to be read in your browser. It holds one reader per site. Adding a site means a new reader in `listingBookmark` (index.html) and its image host in `LISTING_PHOTO_HOSTS` (app.py).

### Notes and follow-ups

Each flat has a timeline. A note with a date becomes a follow-up. A flat can have any number of open follow-ups, and the earliest one drives the table's sort order. Mark a follow-up Done or Cancelled and it stays on the timeline with its closing date. Reopen undoes a mis-click.

### Apple Reminders sync (macOS)

Follow-ups mirror one way into a "Flat Hunt" list in Reminders.

- The reminder title carries the follow-up text and the flat's name. Its notes hold the contact, the area and a link back to the flat page.
- Done ticks the reminder off. Cancelled deletes it. Reopening makes a fresh one.
- Editing a flat's name, society, area or contact updates its open reminders.
- A time you add by hand in Reminders survives later syncs. Only the day moves.
- If Reminders refuses (on first run it asks for permission), the edit rolls back and the page shows the error. A follow-up is never saved without its reminder.

On Linux the sync is off and everything else works.

### Photo and video folders

Each flat gets a folder at `~/FlatHunt/photos/<source>/<price band>/<area>/<society>/<flat> #<id>/`, so Finder alone can browse leads by price band. Edit any of those fields and the app moves the folder and prunes the empty ones left behind. Price bands match the map colours.

JPG, PNG, WebP and GIF show as photos. MP4, MOV, M4V and WebM play in the viewer. HEIC doesn't show, because Firefox can't render it.

### Data

The database and photos live in `~/FlatHunt`, outside the code folder, so deleting or resetting the code never touches your leads. Set `FLATHUNT_DIR` to put them elsewhere. The schema upgrades itself on start, and older databases migrate in place. The server listens on `127.0.0.1:8765` only, never the LAN.

## Run it

You need [uv](https://docs.astral.sh/uv/). It installs FastAPI and uvicorn on first run.

```sh
./start.sh        # macOS: starts the server and opens Firefox once it answers
uv run app.py     # any OS: then open http://127.0.0.1:8765
```

Leaflet and the map tiles load from the internet. Everything else is local.

## Tests

Each test is a self-check script that runs against a temp folder:

```sh
uv run test_maps.py          # Google Maps link parsing
uv run test_folders.py       # folder layout, migration, moves on edit
uv run test_follow_ups.py    # timeline, follow-up migration, sort order
uv run test_reminders.py     # Reminders sync with osascript faked
uv run test_reminders.py --live   # drives the real Reminders app in a throwaway list, then deletes it
uv run test_import.py        # listing photo import with the network faked
```

## Files

- `app.py`: the backend. API, SQLite schema and migrations, photo filing, Reminders sync.
- `index.html`: the whole UI, hash-routed, no build step.
- `start.sh`: launcher.
- `test_*.py`: the self-checks above.
