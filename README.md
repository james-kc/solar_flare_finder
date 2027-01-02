# Solar Flare Finder

Find solar flares that several instruments observed at the same time. The project has a searchable website, a JSON API and a CSV download, covers 1995 to now and updates itself daily.

Instruments: RHESSI, Fermi/GBM, Solar Orbiter's STIX (its flare list, not coverage), SDO/AIA, HMI and EVE (MEGS-A, MEGS-B and ESP), Hinode/EIS, XRT and SOT, IRIS, and SOHO/EIT.

EIT comes from the [monthly image lists](https://sohoftp.nascom.nasa.gov/sdb/soho/eit/lz_genxcat/) on NASA's SOHO server, which run from January 1996 to 18 July 2006, and then from the [EIT catalogue](https://sohoftp.nascom.nasa.gov/sdb/soho/eit/lz_catalog.cat) on the same server. The catalogue also has the position of partial images. It is a 70 MB download each day that an update or backfill needs it. Flares after its last image are "unknown" until NASA adds to it. The times when SOHO flew upside down come from its [roll table](https://soho.nascom.nasa.gov/data/ancillary/attitude/roll/nominal_roll_attitude.dat).

"Observed" means the instrument was taking data during the flare with the flare in its field of view. It does not mean the data contains a usable signal. The website's "About the data" page explains the sources and limits.

The "Best observed" page ranks flares by how many instruments observed them.

## Try it

Needs Python 3.11 or later.

```bash
pip install -e .[dev]
solar-flare-finder flares --start 2013-11-01 --end 2013-12-01    # all flares and RHESSI positions, HEK positions for one month
solar-flare-finder backfill --start 2013-11-01 --end 2013-12-01  # what each instrument observed that month, about an hour
uvicorn solar_flare_finder.web.app:app                           # http://localhost:8000
```

The database is `data/flares.db`, or wherever `SFF_DATABASE` points. Run the tests with `pytest`.

## Host it

On a server with Docker, with your domain name pointing at it:

```bash
export SITE_DOMAIN=flares.example.org
docker compose -f docker/docker-compose.yml up -d --build
```

This runs the website with HTTPS and the daily update. When the first daily update has finished, run the backfill once:

```bash
docker compose -f docker/docker-compose.yml run -d daily backfill
```

`backfill` starts with the newest month and works back to 1995. For each month it loads the HEK positions, then fills in every instrument. RHESSI positions come from the daily update, for every year at once. It only fills in what is missing, so it is safe to stop and run again.

It is slow on purpose, because no archive here publishes a limit on requests. It waits 10 seconds after each reply before asking the same server again, and 60 seconds for LMSAL and LASP. Everything takes about 10 to 11 days and downloads about 120 GB, which is not kept. If a server is down, everything waits while it is tried again up to three times, an hour apart. If it is still down, or refuses a request, the backfill carries on with the other servers. If it cannot load positions, it ends. Run it again later to fill the gaps.

A backfill never starts by itself: not with the website, the daily update or a new version. Only running the command, or turning on the service below, starts one. The daily update does run by itself, and fills in the last 90 days at normal speed, so leave it off on a test server.

`/health/backfill` shows which sources failed in the latest backfill. It returns an error until a backfill finishes without gaps, so an uptime monitor can warn you. It only answers direct requests from the local network, not visitors who come through Caddy. With Docker, only Caddy can reach the site, so read the log instead.

The daily job also writes `flares.db.backup` next to the database. **Copy it to another machine**, because it does not protect you if the server is lost. Point an uptime monitor at `/health`, which fails if the flare list is two days out of date.

### Without Docker

`deploy/` has the settings for running it directly on Debian 13, behind Caddy and a Cloudflare Tunnel on other machines. As root:

```bash
apt install -y curl git python3-venv
useradd --system flares
mkdir -p /opt/solar-flare-finder/data && cd /opt/solar-flare-finder
chown flares data                                                # put an existing flares.db here, if you have one
git clone https://github.com/james-kc/solar_flare_finder repo
cp repo/deploy/*.service repo/deploy/*.timer /etc/systemd/system/  # set Caddy's address in solar-flare-finder@.service
systemctl daemon-reload
bash repo/deploy/update.sh
systemctl enable --now solar-flare-finder@web solar-flare-finder@daily solar-flare-finder-update.timer
```

When the first daily update has finished, start the backfill with `systemctl enable --now solar-flare-finder-backfill`. Once you have turned it on, it continues after a reboot or a new version. `systemctl disable --now solar-flare-finder-backfill` turns it off. Watch it with `journalctl -fu solar-flare-finder-backfill`. To fill gaps, start it again with `systemctl start solar-flare-finder-backfill`. When nothing is missing, turn it off.

It then looks at `main` every five minutes, and installs a new version once its tests have passed on GitHub. If the site does not work afterwards, it goes back to the previous version and waits for a newer one. See what it did with `journalctl -u solar-flare-finder-update`. It does not change the files in `/etc/systemd/system`. A new version adds its empty columns to the database itself. If it needs a column that may not be empty, it is undone until you [add it](#add-a-new-column-to-an-existing-database).

### Add a new column to an existing database

When the website or the daily job starts, it adds any column that the new version needs and the database lacks. The new column is empty for the existing rows, which are otherwise unchanged. Nothing else in the database is changed.

A column that may not be empty cannot be added this way. Start-up then stops with an error that names the column, and the website does not start. Add it by hand first. Back up the database before any change to it:

```bash
python3 - data/flares.db <<'END'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1], timeout=60)
db.execute("VACUUM INTO ?", (sys.argv[1] + ".before-change",))
db.execute("ALTER TABLE instrument_observations ADD COLUMN example INTEGER")  # the column that is missing
END
```

With Docker, start it with `docker compose -f docker/docker-compose.yml run --rm -T --entrypoint python daily - data/flares.db <<'END'` instead. Without Docker on a server, run it as the user that owns the database.

Results stored before the images column was added show "yes" instead of a number until they are worked out again.

### Limits and updates

Each visitor can start 60 new light curve downloads an hour, counted by address, and all visitors together 300. If you use your own proxy instead of the Docker setup, start uvicorn with `--host 127.0.0.1` and have the proxy set `X-Forwarded-For`, replacing any value the visitor sent. If the proxy is not on the same machine, also set `FORWARDED_ALLOW_IPS` to its address. Otherwise all visitors share one limit.

`docker/requirements.txt` fixes the package versions. To get security updates, change the versions there, run the tests and rebuild.

## Add an instrument

1. Write a class in `solar_flare_finder/instruments/` with a `spec`, which names its mission, and a `windows(start, end)` method that says when the instrument was taking data and where it pointed. `iris.py` is a short example. Mark each separate image with `image=True`, so that it is counted.
2. Add it to the list in `solar_flare_finder/instruments/__init__.py`.
3. Add a test with a small sample of its data to `tests/test_instruments.py`.
4. Run `solar-flare-finder backfill --instrument NAME`. It uses the positions that are already stored.

The matching, database, website, API and CSV need no other changes, apart from the text: describe the source on the About page, and if it takes separate images, add it wherever "XRT, SOT and EIT" are named.

A source that only lists detected flares, rather than when it was watching, is a flare list. `stix.py` is the example. Its `spec` sets `detections_only=True`, and it has a `detections(start, end)` method instead of counting coverage. Its results are "listed" or "unknown", and it never gives a share of a flare.

### STIX's history

STIX's flare list comes from the [stix_flarelist_science repository](https://github.com/hayesla/stix_flarelist_science), under the BSD 3-Clause licence. The newest list file is found each day, and it is read once per change. To load STIX's history on its own, run `solar-flare-finder backfill --instrument STIX`. Do not run it while another backfill is running. Each flare is matched to the closest listed peak within five minutes, and a detection counts for one flare only. After a newer list is published, the same command checks every unknown result after the old list's last day again. The daily update checks only the last 90 days.

**Hidden from STIX.** A flare is hidden when it was on the far side of the Sun as seen from Solar Orbiter. Only HEK positions are used. SWPC and XRS positions are too rough: on the listed flares they would hide 8 to 9% of flares that STIX saw. RHESSI's positions do not reach STIX's years, as RHESSI stopped in 2018. A flare is hidden when it is past the spacecraft's limb by more than three times its position error, plus half a degree. The error is 50 arcseconds for HEK, and it grows towards the Sun's edge as seen from Earth. HEK's 50 arcseconds is measured: against STIX's list, on the live site's HEK positions, the median difference is 29 arcseconds and 90% are within 94. At this margin, 135 of the 5,462 listed flares with a usable HEK position would still be called hidden (about 1 in 40). None of them has a HEK position within 100 arcseconds of STIX's, so each is a wrong position or a different flare at nearly the same time. Solar Orbiter's place between list rows is interpolated, but not across a gap longer than 14 days, and not after the last row. A flare in the list is never hidden. Results stored before this existed are worked out again by `solar-flare-finder backfill --instrument STIX`. It changes only STIX's unknown results that have no hidden answer yet, and it uses the stored positions, so a changed position is worked out again too. Run it after any other backfill has finished. The daily update does the last 90 days by itself.

## Release a citable version

Run `solar-flare-finder export solar_flares.csv` and upload the file to [Zenodo](https://zenodo.org), which gives it a DOI.

## The original catalogue

[instr_observed_flare_list.csv](instr_observed_flare_list.csv) was made by the original IDL code, on the [idl-codebase](https://github.com/james-kc/solar_flare_finder/tree/idl-codebase) branch, for 2010-04-13 to 2019-05-30. Known problems:

- 2,074 flares have the position (0, 0), which means unknown. Ignore their EIS, XRT, SOT and IRIS columns.
- SOT is undercounted, most of all after its filtergrams ended in February 2016, because spectropolarimeter scans were given no width and so could not match.
- 255 or -1 means that the flare times were in the wrong order.
- A few EIS fractions are above 1, and some fractions are not numbers.

`python dev/compare_catalogue.py 2013-11-01 2013-12-01` compares it with the new database.

## Licence

Solar Flare Finder began as an MSci thesis project, written in a programming language that needs an expensive licence. It was rebuilt in Python because the tools needed for science should not be behind a paywall. It is free for everyone to use, and the licence is there to keep it that way.

**Code:** Copyright (C) 2026 James Kavanagh-Cranston, under the [GNU Affero General Public License](LICENSE), version 3 or later. You can use, change and share it. If you share a changed version, or let people use one through a website, you must offer them its code under the same licence. Changes you keep for your own use can stay private.

If this licence stops you using part of the code in another open source project, please open an issue. Other terms may be possible.

**Results:** the CSV files and the results on the website are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). You can use them for anything if you credit James Kavanagh-Cranston, Solar Flare Finder. The original data keeps the terms of the archives it came from.

The fonts and Swagger UI in `solar_flare_finder/web/static/` have their own licences, which are next to them.

## MSci Thesis
[Statistics of Multi-Instrument Observations of Solar Flares](https://github.com/james-kc/solar_flare_finder/blob/main/Statistics%20of%20Multi-Instrument%20Observations%20of%20Solar%20Flares%20-%20James%20Kavanagh-Cranston.pdf)


The thesis is under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), except for figures and other material credited to other sources.
