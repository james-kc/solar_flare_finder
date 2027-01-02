# Solar Flare Finder

A website, JSON API and CSV that show which instruments observed each solar flare since 1995. README.md covers setup, hosting and adding an instrument. docs/architecture.rst covers the layers. docs/roadmap.md lists what is left to do.

## Commands

```bash
.venv/bin/pytest -q                                              # needs Chrome but no network, a few seconds
.venv/bin/ruff check . && .venv/bin/ruff format --check solar_flare_finder tests
.venv/bin/uvicorn solar_flare_finder.web.app:app --port 8000     # restart after Python changes
```

CSS and JavaScript changes only need a page reload.

## Rules

- Instrument adapters only report when and where an instrument was looking. All matching and fractions live in `core/matching.py`.
- All times are naive UTC datetimes.
- An unknown position is NULL, never (0, 0). Keep "unknown", "not observed", "not operational" and "not checked yet" distinct.
- Raise `NoData` when an archive has not published something, so that it becomes "unknown" and not "not observed".
- Pages are server-rendered and must work without JavaScript, apart from the graph. No JavaScript framework.
- Tests use small samples in `tests/samples/`. Not `tests/data/`: `.gitignore` hides every `data/` folder.

## Look

Chosen by the owner from mock-ups, so do not restyle without asking. Indigo on cool greys with a little gold. Warm colours mean flare class, teal means coverage, shown as shaded cells with the number. Light and dark are equally important. Design for computers first, then check at phone width (390 px) that nothing overflows.

On the flare page, the graph and the "Who was observing" rows share one time axis. Their side margins come from `--left` and `--right` in `style.css`, and `light_curves.js` moves both when zooming.

## Traps

- **HEK positions come before results.** A changed position or time deletes that flare's results for every instrument (`forget_observations`). A full backfill loads each month's positions first (HEK only: RHESSI's come from the daily update, for every year), but `backfill --instrument NAME` uses the stored ones.
- **Backfills are slow on purpose.** `sources.slowly()` makes them wait between requests to the same server. Do not bypass it or run several at once.
- **HCR replies are ISO-8859-1**, not UTF-8.
- **New database columns:** start-up adds any missing nullable column (and its index) with `add_missing_columns`. A column that cannot be empty stops start-up with an error, and then it must be added by hand after a backup. Never drop, rename or retype a column in code.
- **GOES files** count time from 1970 or from 2000-01-01 12:00, depending on the product. Read the `units` attribute. Variable and flag names differ too.
- **GOES before March 2001** only has one-minute data in the archive we use.
- **NOAA's peak time** can be the first of two peaks, minutes from the real maximum. Match other catalogues by start to end, not by peak.
- **RHESSI daily files:** counts are compressed to one byte, the flare flag is always empty (use the separate flare list), and jumps in the rate can be attenuators moving.
- **EVE quick-look files** have gaps that the science files do not (39 minutes on 2011-02-15), so do not use them for coverage. The science files are replaced daily for four days.
- **JSOC:** AIA and HMI use different `QUALITY` bits. HMI's `T_REC` is TAI, 34 to 37 seconds ahead of UTC.
- **EVE `.fit.gz` files** must be decompressed before `fits.open` gets them as bytes.
- **Hinode `.geny` files** are IDL save files, so use `scipy.io.readsav`, which needs a real file name. SOT/SP rows there have zero width, so SP comes from HCR.
- **EIT lists** have no position for partial images (`CRPIX` is 0 or 1), so the corners come from `lz_catalog.cat`. They are detector pixels, so turn them by 180° when SOHO was upside down. The last list ends on 2006-07-18, and later images come from the catalogue. Its times are uncorrected, so the last listed image is 47 seconds later there: do not count it twice.
- **The original thesis catalogue** has known errors, listed in the README. Aim to explain differences from it, not for a perfect match.
- **Touch:** redrawing the graph removes the element under the finger, so everything inside the SVG has `pointer-events: none`.

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues on `james-kc/solar_flare_finder`, which is public. See `docs/agents/issue-tracker.md`.

### Triage labels

The five default labels: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root, created when first needed. See `docs/agents/domain.md`.
