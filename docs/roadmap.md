# Roadmap

Last reviewed 2026-12-30.

## Backfill

Instrument results cover only a few periods. Other flares say "not checked yet".

On the live server, once the version with the slow backfill is installed:

1. Copy `deploy/solar-flare-finder-backfill.service` to `/etc/systemd/system`.
2. After a daily update has finished, run `systemctl enable --now solar-flare-finder-backfill`. It takes about 7 to 8 days and downloads about 120 GB, which is not kept. The README explains what it does.
3. Point an uptime monitor at `/health/backfill` on the server's local address. If it fails, start the backfill again later to fill the gaps.

It does not wait for LMSAL, who supply the HEK positions and the EIS, IRIS and SOT/SP records. Still email hek_support@lmsal.com about it: the first email, on 2026-12-27, could not be delivered. If they object, stop the backfill.

## Put it online

- Choose a public server and a domain name, then follow "Host it" in the README. The setup has not been tested with a real domain and certificate, or checked after a full daily update.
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
