# Solar Flare Finder

Find solar flares that several instruments observed at the same time. The project has a searchable website, a JSON API and a CSV download, covers 1995 to now and updates itself daily.

Instruments: RHESSI, Fermi/GBM, SDO/AIA, HMI and EVE (MEGS-A, MEGS-B and ESP), Hinode/EIS, XRT and SOT, IRIS, and SOHO/EIT.

EIT comes from the [monthly image lists](https://sohoftp.nascom.nasa.gov/sdb/soho/eit/lz_genxcat/) on NASA's SOHO server, which run from January 1996 to 18 July 2006, and then from the [EIT catalogue](https://sohoftp.nascom.nasa.gov/sdb/soho/eit/lz_catalog.cat) on the same server. The catalogue also has the position of partial images. It is a 70 MB download each day that an update or backfill needs it. Flares after its last image are "unknown" until NASA adds to it. The times when SOHO flew upside down come from its [roll table](https://soho.nascom.nasa.gov/data/ancillary/attitude/roll/nominal_roll_attitude.dat).

"Observed" means the instrument was taking data during the flare with the flare in its field of view. It does not mean the data contains a usable signal. The website's "About the data" page explains the sources and limits.

## Try it

Needs Python 3.11 or later.

```bash
pip install -e .[dev]
solar-flare-finder flares --start 2013-11-01 --end 2013-12-01    # all flares, HEK positions for one month
solar-flare-finder backfill --start 2013-11-01 --end 2013-12-01  # what each instrument observed that month
uvicorn solar_flare_finder.web.app:app                           # http://localhost:8000
```

The database is `data/flares.db`, or wherever `SFF_DATABASE` points. Run the tests with `pytest`.

## Host it

On a server with Docker, with your domain name pointing at it:

```bash
export SITE_DOMAIN=flares.example.org
docker compose -f docker/docker-compose.yml up -d --build
```

This runs the website with HTTPS and the daily update. Then load the history once:

```bash
docker compose -f docker/docker-compose.yml run -d daily flares
docker compose -f docker/docker-compose.yml run -d daily backfill --instrument IRIS   # wait for flares first, then repeat for each instrument
```

`backfill` only fills in what is missing, so it is safe to stop and run again. Fermi, ESP and RHESSI are the slowest, because they need one file for every day.

The daily job also writes `flares.db.backup` next to the database. **Copy it to another machine**, because it does not protect you if the server is lost. Point an uptime monitor at `/health`, which fails if the flare list is two days out of date.

### Behind a Cloudflare Tunnel

`docker/tunnel.yml` adds this to the setup above:

- A Cloudflare Tunnel, so that the server needs no open ports. It replaces Caddy's own HTTPS.
- A statistics page on port 8080, made by GoAccess from the web log. The tunnel cannot reach it. Use a firewall to choose who can.
- CrowdSec, which looks for known attack patterns in the web log. It reports them and does not block anyone.

Put this in `docker/.env`, then run `docker compose up -d --build` in `docker/`. The site is not public yet:

```
COMPOSE_FILE=docker-compose.yml:tunnel.yml
SITE_DOMAIN=:80
```

To make it public, create a tunnel in Cloudflare, add these two lines and run `docker compose up -d` again. In the tunnel, send your domain to `http://caddy:80`, never to port 8080.

```
COMPOSE_PROFILES=public
TUNNEL_TOKEN=the token from Cloudflare
```

Two cron jobs write `alerts.txt` and `vulnerabilities.txt` next to the statistics:

```
0 * * * * bash /path/to/solar_flare_finder/deploy/security_check.sh alerts
30 3 * * 0 bash /path/to/solar_flare_finder/deploy/security_check.sh vulnerabilities
```

The exact versions of the added images are in `tunnel.yml` and `security_check.sh`. To update them, change them there.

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

It then looks at `main` every five minutes, and installs a new version once its tests have passed on GitHub. If the site does not work afterwards, it goes back to the previous version and waits for a newer one. See what it did with `journalctl -u solar-flare-finder-update`. It does not change the files in `/etc/systemd/system`, or add columns to the database: a version that needs a new column is undone until you [add it](#add-a-new-column-to-an-existing-database).

### Add a new column to an existing database

A new version can need a column that an existing database does not have. Add it before you install that version, or the website will not work. The old version ignores it.

| Needed for | Table | Column |
| --- | --- | --- |
| Number of images | `instrument_observations` | `images INTEGER` |

Back up the database first. This does both, and stops if the backup fails or already exists:

```bash
python3 - data/flares.db <<'END'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1], timeout=60)
db.execute("VACUUM INTO ?", (sys.argv[1] + ".before-images",))
db.execute("ALTER TABLE instrument_observations ADD COLUMN images INTEGER")
END
```

With Docker, start it with `docker compose -f docker/docker-compose.yml run --rm -T --entrypoint python daily - data/flares.db <<'END'` instead. Without Docker on a server, run it as the user that owns the database.

Results stored before this show "yes" instead of a number until they are worked out again.

### Limits and updates

Each visitor can start 60 new light curve downloads an hour, counted by address, and all visitors together 300. If you use your own proxy instead of the Docker setup, start uvicorn with `--host 127.0.0.1` and have the proxy set `X-Forwarded-For`, replacing any value the visitor sent. If the proxy is not on the same machine, also set `FORWARDED_ALLOW_IPS` to its address. Otherwise all visitors share one limit.

`docker/requirements.txt` fixes the package versions. To get security updates, change the versions there, run the tests and rebuild.

## Add an instrument

1. Write a class in `solar_flare_finder/instruments/` with a `spec`, which names its mission, and a `windows(start, end)` method that says when the instrument was taking data and where it pointed. `iris.py` is a short example. Mark each separate image with `image=True`, so that it is counted.
2. Add it to the list in `solar_flare_finder/instruments/__init__.py`.
3. Add a test with a small sample of its data to `tests/test_instruments.py`.
4. Run `solar-flare-finder backfill --instrument NAME`.

The matching, database, website, API and CSV need no other changes, apart from the text: describe the source on the About page, and if it takes separate images, add it wherever "XRT, SOT and EIT" are named.

## Release a citable version

Run `solar-flare-finder export solar_flares.csv` and upload the file to [Zenodo](https://zenodo.org), which gives it a DOI.

## The original catalogue

[instr_observed_flare_list.csv](instr_observed_flare_list.csv) was made by the original IDL code, on the [idl-codebase](https://github.com/james-kc/solar_flare_finder/tree/idl-codebase) branch, for 2010-04-13 to 2019-05-30. Known problems:

- 2,074 flares have the position (0, 0), which means unknown. Ignore their EIS, XRT, SOT and IRIS columns.
- SOT is undercounted, most of all after its filtergrams ended in February 2016, because spectropolarimeter scans were given no width and so could not match.
- 255 or -1 means that the flare times were in the wrong order.
- A few EIS fractions are above 1, and some fractions are not numbers.

`python dev/compare_catalogue.py 2013-11-01 2013-12-01` compares it with the new database.

## MSci Thesis
[Statistics of Multi-Instrument Observations of Solar Flares](https://github.com/james-kc/solar_flare_finder/blob/main/Statistics%20of%20Multi-Instrument%20Observations%20of%20Solar%20Flares%20-%20James%20Kavanagh-Cranston.pdf)
