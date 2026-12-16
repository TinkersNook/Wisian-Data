# Wisian data

A daily GitHub job that builds the folder the app reads its extra data from, and publishes it with GitHub Pages.

## What it does each day (about 03:20 UTC)

1. Fetches the Darwin snapshots of the finished days (yesterday, and the two days before it if not yet complete) from the Rail Data Marketplace.
   A snapshot holds only part of a day's trains, so all 24 hourly snapshots of a day are fetched and combined (about 8 minutes a day).
   Requests are spaced 1.5 seconds apart and retried after a pause on HTTP 429. Today is not used until it has finished.
2. Takes every passenger train from it, names and places the stations from the NaPTAN rail stops (downloaded by the job, refreshed weekly),
   and writes `national.rail.tt`: the last seven days, one per weekday, so the app has real times for the weekday it needs.
3. About once a week (when the published bus data is a week old, or when "Rebuild the bus data now" is ticked in Run workflow) downloads the Bus Open Data
   Service timetables of all Great Britain (about 2.2 GB; needs the `BODS_KEY` secret, your free BODS API key) and builds the bus stops, routes and
   lines for `great-britain.map` and `South East.map` (`lib/busexport.py`, areas in `update.py`). Other days the published bus files are carried over.
   If the build fails the published bus files stay and the run ends red.
4. Fills `rail.json`, `status.json` and the bus `manifest.json`, copies the track files from `static/`, and publishes the lot.
5. Commits `last-run.txt` so GitHub does not switch the schedule off after 60 days without activity.

If a step fails the data already published stays, the job ends red and GitHub emails you.
`status.json` (published beside the data) lists the bus build (`buses`) and what was fetched (`snapshots`: hours fetched per day), how many trains per day, `completeDays`
(days built from at least 20 hourly snapshots, or from a timetable file) and the stops NaPTAN could not place.

## Setting it up (once)

1. Create a public repository named `wisian-data` on GitHub. The data address is then `https://<your user name>.github.io/wisian-data/`.
2. Settings, Pages, Build and deployment, Source: **GitHub Actions**.
3. Settings, Secrets and variables, Actions, New repository secret: name `RDM_KEY`, value the consumer key of the Darwin Real Time Train
   Information snapshots subscription. Type it in yourself; it is only ever read by the job.
4. Copy everything in this folder (including the hidden `.github` folder) into the repository folder, commit and push in GitHub Desktop.
5. Actions tab, "Update data", Run workflow. Afterwards open `https://<your user name>.github.io/wisian-data/status.json`.

## Filling in missing days from timetable files (optional, once)

The snapshot service only keeps about two days, so a new repository starts with two days and gains one a day. To have all
seven weekdays at once, put Darwin timetable files for the missing days in a `seed` folder in the repository (Add file, Upload files).
Each daily timetable file holds its own day and the next, so two files cover four days: for example the files whose names start
`20261210` and `20261212` and end `_v8.xml.gz` (the large ones, about 8 to 11 MB). The job uses them only for days it has no snapshot
for, and ignores them once those days are held or too old. They can be deleted afterwards. `status.json` shows `seedFiles`.

## Folder

- `update.py` runs the job; `lib/rdm.py` the snapshot API client; `lib/busexport.py` the bus exporter; `lib/trains.py` the timetable builder.
- `static/` the track files published as they are (replace them with newer ones when you rebuild them with the tool folder). Its bus files and
  `manifest.json` are now only a fallback for a first run whose bus build fails; once the job has built bus data they can be deleted.
- `tests/run-tests.sh` runs the job against a stand-in API (needs a snapshot file and Stops.csv).
