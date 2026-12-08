# Flat tracker

A local web app for tracking flat leads while house hunting in Ahmedabad. It's one FastAPI file, one HTML page and a SQLite database, with photos kept in plain folders on disk. I built it with Claude Code. The first version took about 80 minutes on 30 Nov 2026, and six more sessions up to 8 Dec added the rest.

## How it was built

| What | Count |
|---|---|
| Claude Code sessions | 7, from 30 Nov to 8 Dec 2026 |
| Cost | about $73 |
| Tokens | 130.8M |
| Turns, prompts I typed | 63 |
| Model calls | 816 |
| Tool calls | 1,094 |
| Subagents | 5 |
| Context compactions | 7 |
| Time in sessions | about 6 h 20 min |
| Lines added / removed | 4,217 / 286 |
| Models | Claude Opus 5.5, plus Fable 5.2 for two subagents |

| Date (IST) | What the session did | Cost |
|---|---|---|
| 30 Nov | First build: the FastAPI app, map, flat pages, photo folders and follow-up timeline | $12.96 |
| 30 Nov | Apple Reminders sync, run alongside the first build | $2.79 |
| 30 Nov | The first version of this README | $1.47 |
| 1 Dec | Full-window photo viewer and the housing.com import. A map layer of landmarks was tried and dropped | $15.41 |
| 6 to 7 Dec | Nearby places from Google, Reminders pull-back, Flats cards, the Follow-ups page, shared filters and place dots on the map | $25.12 |
| 7 Dec | Loan EMIs and totals, and deleting a flat | $5.64 |
| 8 Dec | Profiles with rename and delete, the Bopal loader and this README update | about $10 |

- Tokens split into 126.7M cache reads, 2.79M cache writes, 250K fresh input and 1.07M output, 523K of which was thinking. Every model call re-sends the conversation so far, and that's why cache reads swamp everything else.
- Cost is Claude Code's own per-session counter at API list prices. A subscription plan bills differently. The 8 Dec session had no saved counter yet, since Claude Code writes it when a session ends. Its cost comes from its per-call token counts at the rates the other six sessions imply, and it runs a little low because compaction calls aren't in those counts.
- All five subagents ran on 6 to 7 Dec. Two built the backend and the frontend in parallel on Fable 5.2 and cost $18.63 between them, three quarters of that session. The other three fetched map API pricing pages.
- 320 of the tool calls went to Chrome DevTools. Claude opened the running app, took screenshots and hovered over map pins to check its own UI changes.
- Time in sessions runs from each session's first prompt to its last reply. The Reminders session ran inside the first build's window, so that stretch counts once. Lines come from git across every commit.
- Not counted: a one-off $0.07 SDK call that reformatted a prompt. Two commits, the missing details column on 3 Dec and a photo folder fix on 6 Dec, have no Claude Code session on record.

## Features

### Flats

The home page (`#/`) is for browsing. Each lead is a card that reads in the order I compare flats:

1. Price, and the rate per sq ft of full build. Hover the price for a loan table: EMIs over 10, 15 and 20 years at 7.6% for an 80% and a 90% loan, plus the 5% registry and the down payment each one leaves you. A Total row under each loan adds registry, down payment and every instalment, per term.
2. Carpet, full build, carpet %, BHK and floor.
3. The first three photos, with a "+N" for the rest. A click opens the viewer on the whole gallery.
4. Distance to the nearest hospital, main road, park, derasar and mandir. Hover a distance for the place name and drive time.
5. Name, status, a Delete button, the next follow-up (red when overdue) and tags for a missing contact, Maps link or pin.

"Sort by" orders the cards by next follow-up, price, rate, carpet area, carpet %, distance to any of the five places, or last update. Leads missing the sorted value always go last.

### Filters

Flats, Follow-ups and Map share one filter bar, and the browser remembers it across pages, reloads and profiles.

- Search matches flat name, society, area and contact.
- Status, price, carpet area, full build, BHK, rate per sq ft, carpet %, area and source are tick lists.
- "Has / missing" asks for leads that have, or lack, a contact, map pin, Maps link, photos, price, carpet area, full build area, nearby places or an open follow-up.
- "Nearby" keeps leads with a hospital, main road, park, derasar or mandir within 500 m to 5 km.

Different filters combine with AND. Ticks inside one list combine with OR. So "55-60 L or 60-65 L, has photos, mandir within 2 km" is three clicks. Active filters show as chips you can remove one at a time, next to a count like "2 of 19 leads". The default hides Rejected leads, and Shortlisted doubles as a wishlist.

### Follow-ups

`#/follow-ups` is the to-do list: one row per open follow-up, grouped into Overdue, Today and Upcoming. Each row has Done and Cancel, and it moves with "+1 day", "+3 days", "+1 week" or a date picker. A move on an overdue item counts from today. Below the table sits a list of leads with no open follow-up, which are the ones with no next step.

### Map

`#/map` puts every pinned lead that passes the filters on an OpenStreetMap map through Leaflet.

- Flats within 25 m of each other share one pin, a pill with a coloured dot per flat.
- "Colour by" switches the dots between status, price, carpet area, full build area, BHK, rate per sq ft and carpet as a % of full build. A legend follows the choice.
- Hovering a pin opens a card for the whole building: each flat's facts, the same loan table, nearby distances, next follow-up, photos, videos and notes. The card stays open while the mouse is on it.
- "N leads have no pin yet" opens a list of them, so a filter never hides a lead silently.
- "Places found" has a tick box each for hospitals, parks, derasars and mandirs. Ticking one draws every place of that kind the nearby lookups have found as a small dot, with its name on hover. The dots ignore the lead filters, and the browser remembers the ticks.

### Flat page

`#/flat/<id>` shows everything about one lead.

- Facts, including two computed ones: carpet as a % of full build, and rate per sq ft of full build.
- A status menu (New, Visited, Shortlisted, Rejected). Each change is logged on the timeline.
- Delete, also on the Flats and map cards. After a confirm it removes the lead, its notes and follow-ups, their Apple Reminders items, its nearby data and its photo folder, then prunes the folders that leaves empty. The map's place dots stay, since other leads share them.
- A mini map. Click it to set the pin, or to move it after a confirm.
- A Nearby table: the nearest place of each kind with its straight-line distance, road distance and drive time, and a button to look them up again.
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

### Nearby places

For each pinned lead the app finds the nearest hospital, park, derasar, mandir and main road, and how far each is by road.

- Hospitals, parks, derasars and mandirs come from Google's Places API. "Derasar" means the nearest Shwetambar derasar or Sthanakvasi upashray. Places with Digambar in the name are skipped. Road distance and drive time come from Google's Routes API. Each lookup sends that flat's coordinates to Google.
- Main roads come from OpenStreetMap. That covers the national highways and the ring road, plus city arteries such as Satellite Road, 132 Ft Ring Road and Ashram Road. The app downloads them once into `~/FlatHunt/highways.json` and measures against them locally. Delete that file to download a fresh copy.
- A lookup runs when a lead is saved with a new pin, from the flat page's button, or through "Look up nearby places for N leads" on the Flats page. That button takes every pinned lead that passes the filters, including leads that already have data, and asks before it looks those up again.
- A lookup searches 5 km out. A kind with nothing in range shows "-".
- Every place a lookup finds is saved, not only the nearest, and feeds the map's "Places found" dots. A place found from several flats is saved once.
- Google data is kept for 30 days. Each start of the app clears nearby results and saved places fetched longer ago than that. The Flats page then says how many pinned leads have no nearby places, and "Show them" filters down to those leads so the look up button refreshes only them. A fresh lookup restarts the 30 days. `GOOGLE_KEEP_DAYS` in `app.py` sets the number.

The Google key goes in `~/FlatHunt/google-maps-key.txt`, one line, or in a `GOOGLE_MAPS_API_KEY` environment variable. The key's Cloud project needs "Places API (New)" and "Routes API" enabled and a billing account linked. One flat takes 5 searches and 5 route elements, far inside Google's monthly free allowance for personal use. Without a key everything else still works and the lookup buttons say what's missing.

The place dots put Google's places on an OpenStreetMap map, which Google's terms don't allow. That was a deliberate choice for a private, short-lived app. The 30-day limit follows Google's rule for stored coordinates.

### Notes and follow-ups

Each flat has a timeline. A note with a date becomes a follow-up. A flat can have any number of open follow-ups, and the earliest one is the "next follow-up" the Flats page sorts by. Mark a follow-up Done or Cancelled and it stays on the timeline with its closing date. Reopen undoes a mis-click. The same Done, Cancel and move controls as the Follow-ups page sit on each open entry.

### Apple Reminders sync (macOS)

Follow-ups mirror into the active profile's list in Reminders, and two kinds of change come back. Default uses "Flat Hunt" and every other profile gets "Flat Hunt (<name>)".

- The reminder title carries the follow-up text and the flat's name. Its notes hold the contact, the area and a link back to the flat page. The link names the profile, so clicking it switches to that profile first.
- Done ticks the reminder off. Cancelled deletes it. Reopening makes a fresh one.
- Editing a flat's name, society, area or contact updates its open reminders.
- A time you add by hand in Reminders survives later syncs. Only the day moves.
- Moving a follow-up's day in the app moves the reminder.
- Tick a reminder off on your phone or Mac and the follow-up becomes Done here. Change its day there and the day changes here. The app checks when you open Flats, Follow-ups or Map, at most once a minute, and a small notice says how many changed. A reminder deleted by hand changes nothing here.
- If Reminders refuses (on first run it asks for permission), the edit rolls back and the page shows the error. A follow-up is never saved without its reminder.

On Linux the sync is off and everything else works. `FLATHUNT_REMINDERS=off` turns it off on a Mac too, which is handy for trying the app against test data.

### Photo and video folders

Each flat gets a folder at `~/FlatHunt/profiles/<profile>/photos/<source>/<price band>/<area>/<society>/<flat> #<id>/`, so Finder alone can browse leads by price band. Edit any of those fields and the app moves the folder and prunes the empty ones left behind. Price bands match the map colours.

JPG, PNG, WebP and GIF show as photos. MP4, MOV, M4V and WebM play in the viewer. HEIC doesn't show, because Firefox can't render it.

### Profiles

A profile is a separate set of leads with its own database, photo folders and Reminders list. The menu at the top right shows the active one. Pick another profile to switch, or "New profile…" to make one and switch to it. The page reloads on the new profile while the server keeps running, and the next start opens whichever profile was active last.

- Every profile shares the Google key, `highways.json` and the filters the browser remembers.
- Names take letters, digits, spaces, "-" and "_". Typing "rental" opens Rental instead of making a second one, since macOS folder names ignore case.
- A tab left open on the old profile refuses to load or save and asks for a reload, so it can't edit the lead with the same number in the new profile.
- "Rename profile…" renames the active profile's folder and its Reminders list, and rewrites the links in its open reminders. Done reminders keep the old link, which then says the profile no longer exists.
- "Delete profile…" asks you to type the profile's name, then deletes its leads, photos and its whole Reminders list, done items included, and switches to Default.
- Default can't be renamed or deleted, so there is always a profile to fall back to.

### Data

Everything lives in `~/FlatHunt`, outside the code folder, so deleting or resetting the code never touches your leads. Set `FLATHUNT_DIR` to put it elsewhere.

```
~/FlatHunt/
  google-maps-key.txt, highways.json   shared by every profile
  active-profile.txt                   the profile the next start opens
  profiles/<name>/flats.db, photos/    one folder per profile
```

The schema upgrades itself on start, and older databases migrate in place. Installs from before profiles kept `flats.db` and `photos/` straight in `~/FlatHunt`. The first start moves both into `profiles/Default/`, keeps the "Flat Hunt" Reminders list for Default and rewrites the links in its open reminders to name the profile. There's nothing to do by hand. The server listens on `127.0.0.1:8765` only, never the LAN.

## Run it

You need [uv](https://docs.astral.sh/uv/). It installs FastAPI and uvicorn on first run.

```sh
./start.sh        # macOS: starts the server and opens Firefox once it answers
uv run app.py     # any OS: then open http://127.0.0.1:8765
```

Leaflet and the map tiles load from the internet, and nearby lookups call Google and OpenStreetMap. Everything else is local.

## Tests

Each test is a self-check script that runs against a temp folder:

```sh
uv run test_maps.py          # Google Maps link parsing
uv run test_folders.py       # folder layout, migration, moves on edit
uv run test_follow_ups.py    # timeline, follow-up migration, sort order
uv run test_reminders.py     # Reminders sync with osascript faked
uv run test_reminders.py --live   # drives the real Reminders app in a throwaway list, then deletes it
uv run test_import.py        # listing photo import with the network faked
uv run test_nearby.py        # nearby places with Google and OpenStreetMap faked
uv run test_profiles.py      # moving into Default, switching, rename, delete, the stale-tab guard
```

The page has its own check for the filter and sort logic. Open `http://127.0.0.1:8765/#/selfcheck` and it prints "ok".

To try the app without touching your leads or Reminders:

```sh
FLATHUNT_DIR=/tmp/flathunt-test FLATHUNT_REMINDERS=off uv run app.py
```

## Files

- `app.py`: the backend. API, SQLite schema and migrations, profiles, photo filing, Reminders sync, nearby places.
- `index.html`: the whole UI, hash-routed, no build step.
- `start.sh`: launcher.
- `test_*.py`: the self-checks above.
- `misc/add_bopal_flats.py`: one-off loader. Through the running app's API, it makes a Bopal profile holding 23 leads copied from a broker's sheet, each pinned from Google Maps.
