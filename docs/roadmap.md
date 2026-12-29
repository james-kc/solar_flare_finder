# Roadmap

Last reviewed 2026-12-29.

## Load the full history

Instrument results cover only November 2013 and late September 2026 onwards. AIA, HMI and ESP have none until they are backfilled or, for the last 90 days, until the next daily update. Other flares say "not checked yet".

EIT does not need LMSAL, so load it first: `solar-flare-finder backfill --instrument EIT`. For the rest:

1. Email hek_support@lmsal.com to ask LMSAL whether they accept the number of requests, and wait for their reply. The first email, on 2026-12-27, could not be delivered. Their services supply the HEK positions and the EIS, IRIS and SOT/SP records.
2. Run `solar-flare-finder flares` to load HEK positions for every year. **Do this before step 3**, because a new position deletes that flare's results.
3. Run `solar-flare-finder backfill --instrument NAME` for each instrument, **including EIT again**, because step 2 deletes its results for every flare whose position changed. It can be stopped and restarted.

Rough estimate: 30 hours or more, and about 110 GB of downloads, mostly for Fermi and ESP. Files are not kept.

## Put it online

- Choose a public server and a domain name, then follow "Host it" in the README. `deploy/` already runs the site on a private server. Neither it nor the Docker setup has been tested with a real domain and certificate, or checked after a full daily update.
- Copy the nightly backup to another machine.
- Point an uptime monitor at `/health`.

## Make it reusable

- Choose a licence. `LICENSE` is empty, so nobody can clearly reuse the code yet.
- Publish the first CSV on Zenodo for a DOI, after the history is loaded.

## Not tested yet

- Safari, Firefox and real phones, most of all pinching to zoom the graph.
- Touch on the graph has no permanent automated test. Zooming with a mouse does.

## Known limits

- SAM and MEGS-P, the other parts of EVE, are not listed. SAM used the MEGS-A detector, and MEGS-P is exposed with MEGS-B.
- ESP files for some days in December 2026 lack 12 to 18% of their samples, so ESP shows short gaps then.
- Saved light curves are never deleted, at up to about 100 KB a flare.
- Graphs hold about 1,000 points per curve, so zooming in on a long flare does not show finer data.
- Recent flares come from GOES-18, which is fixed in `build_flare_list.py`. Change it when NOAA retires that satellite.
- Eight flares in November 2013 have EIS observations here but not in the thesis catalogue. The reason is not known.
