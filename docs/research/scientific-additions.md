# What to add next, ranked by scientific value

Researched 2026-12-31. This is a recommendation, not a decision. Nothing here has been built.

**How to read it.** A claim with a link is what that source says. "Measured" means I worked it out from the linked files and this computer's `data/flares.db`. "My view" is judgement. The database has the full flare list, but instrument results for only 1,272 flares, and HEK positions for only a few months. Counts that depend on those are marked.

## Recommendation

Do these four first, in this order:

1. **Use RHESSI's flare positions.** Small job, and best done before the backfill.
2. **Say whether the slit was near the flare, and in what mode**, for IRIS and EIS. This fixes the biggest weakness in what "observed" means today.
3. **Search for instruments that observed at the same time**, and during the rise. The data is already stored.
4. **Add Solar Orbiter/STIX.** The most valuable new instrument.

| Rank | Addition | Value | Effort | Public record checked? |
| --- | --- | --- | --- | --- |
| 1 | RHESSI positions, plus NOAA columns we discard | High | Small | Yes, already downloaded by the site |
| 2 | Slit distance, mode, cadence and lines (IRIS, EIS) | Very high | Medium | Yes, already downloaded by the site |
| 3 | "At the same time" and "during the rise" searches | High | Small to medium | Not needed |
| 4 | STIX | Very high | Medium | Yes |
| 5 | Active region magnetic class, then CMEs | High | Small, then medium | Yes |
| 6 | Hard X-rays outside the RHESSI years: Konus-Wind, Yohkoh | High for 1995 to 2002 | Small each | Yes |
| 7 | AIA saturation | Medium to high | Small to medium | Yes |
| 8 | EOVSA radio | Medium to high | Medium | Yes, but only as a wiki page |
| 9 | DKIST | Few flares now, growing | Small to medium | Yes |
| 10 | Solar Orbiter SPICE and EUI close-ups | High per flare | Large | Yes |

## The first four

### 1. RHESSI positions, and columns we already download

EIS, IRIS, XRT and SOT can only be matched if the flare has a position. In this database 48,974 of 82,393 flares have none. HEK will fill some during the backfill, but the query the site uses returned nothing for July 2004 and December 2006, and did return flares for April 2008.

The site already downloads the [RHESSI flare list](https://umbra.nascom.nasa.gov/rhessi/hessidata/dbase/hessi_flare_list.txt) to set its flare flag. The same rows hold a position and a flag saying whether it is valid (`P1`).

Measured:

- 15,837 flares with no position have a valid RHESSI position during the flare: 5,471 before Hinode's first data, 1,276 from then to April 2010, and 9,090 from May 2010 to 2018. This is an upper limit, because HEK will supply some of the later ones.
- In November 2013, where HEK is loaded, RHESSI could still place 70 of the 109 flares left without a position.
- Where both exist, RHESSI and the stored position differ by 23 arcsec in the middle case. 8% differ by more than 200 arcsec, so some matches are the wrong flare or a wrong position. It should rank below HEK and SWPC, with its own label.

**Why before the backfill:** a changed position deletes that flare's results for every instrument.

In the same job, keep four columns of [NOAA's flare report](https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/multi/l2/data/xrsf-l2-flrpt_science/csv/) that `parse_report` ignores: `background_irrad`, `integrated_irrad_peak`, `integrated_irrad_end` and `peak_saturated`. They give a background-subtracted class and the X-ray fluence. This matters most for small flares: the first row for 2026 is a C1.7 with a background of C1.3. The RHESSI list also gives the attenuator state at the peak.

### 2. Was the slit near the flare?

"Observed" for IRIS currently uses the size of the whole image field (`xFov`), not the spectrograph's. For the X1 flare of 2014-03-29, the [registry record](https://www.lmsal.com/hek/hcr?cmd=search-events-corr&outputformat=json&instrument=IRIS&startTime=2014-03-29T16:00&stopTime=2014-03-29T19:00&limit=2) has an image field 183 arcsec wide, but a raster only 14 arcsec wide.

Measured, for the IRIS flares marked "observed" in two months:

| Month | "Observed" | Raster within 10 arcsec of the flare position | Within 20 arcsec |
| --- | --- | --- | --- |
| November 2013 | 17 | 3 | 6 |
| October 2026 | 44 | 20 | 32 |

So many "observed" flares have slit-jaw images, but perhaps no spectra of the flare. Two months is a small sample. A position is one point, while ribbons are extended, so a distant slit can still cross a ribbon.

People need this:

- The paper this project builds on [warns](https://ar5iv.labs.arxiv.org/html/1703.04412) that "the EIS or IRIS slits may not have been precisely aligned with the flare ribbons", and that the EIS slit "may not have been over the flare site at the opportune time".
- The example search in the [NJIT flare database paper](https://ar5iv.labs.arxiv.org/html/1702.02991) filters IRIS by slit positions, width and cadence.
- The thesis asks for slit size and raster settings as "powerful filters" (section 4.1).

The registry reply we already download has what is needed. IRIS: `raster_fovx`, number of steps, step size, cadence, exposure and spectral windows. EIS: study name, lines and number of rasters.

Suggested results (my view):

- **Separate the two parts of IRIS:** slit-jaw images and spectrograph.
- **Show the distance** from the flare to the raster in arcsec, not a yes or no. Never say "slit on the ribbon": the record cannot prove it.
- **Show the mode** (sit-and-stare or raster), the time per raster and the lines.

A sit-and-stare record has a raster width of 0, so using that width directly as the field of view would lose every one. EIS needs the time per raster most: in November 2013 it was typically 5 minutes, but over an hour for the slowest tenth.

This needs new database columns, so add it before the backfill if possible. If not, only IRIS and EIS need loading again.

### 3. At the same time, and during the rise

"Observed by RHESSI and IRIS" does not mean they overlapped. One may have seen the rise and the other the decay. The "Best observed" page can already work out shared time (`all_at_once`), but the search cannot use it. The fractions for the rise are in the CSV and API, but there is no filter for them.

Add two search options: a least shared time for the chosen instruments, and a least coverage of the rise. The rise is a stand-in for the impulsive phase, when hard X-rays usually peak. No new data is needed. The shared time should be stored or worked out from the saved windows, whichever is fast enough. XRT, SOT and EIT need a different rule, such as "an image within a minute".

### 4. Solar Orbiter/STIX

Hard X-ray imaging has had no RHESSI since 2018, and STIX adds a second viewpoint. [Jeffrey et al.](https://arxiv.org/abs/2401.16032) say that STIX with X-ray missions at Earth will give the first reliable directivity measurements in decades, and demonstrate it with STIX and Fermi/GBM, which the site already has. The thesis also names Solar Orbiter as a next step.

**Record:** the STIX team's [science flare list](https://github.com/hayesla/stix_flarelist_science), one 20 MB CSV. It has times, counts in five bands, attenuator state, the spacecraft's position, the light travel time to Earth, whether Earth could see the flare, and its position **as seen from Earth**. So the site would not have to do the geometry that the thesis worried about.

Measured, for 2021-02-14 to 2026-02-28, after correcting for light travel time and matching peaks within 5 minutes:

- 33,076 STIX flares, of which 15,015 were not visible from Earth.
- 5,413 of 16,485 NOAA flares have a match, including 813 of 1,991 M and X flares.

**Limits:**

- It lists detected flares, not observing time. A missing flare could be behind the Sun as seen from Solar Orbiter, too weak, or missed while STIX was off. Show "in the STIX flare list" or "unknown", unless the geometry shows it was hidden. Never "not observed" from absence alone.
- The list only includes flares above 1,000 counts in 4 to 10 keV, and its authors warn that positions from summer 2025 have a known fault.
- It is updated by hand, its file name changes, and it currently ends in February 2026.

Leave the 15,015 far-side flares out at first. They have no GOES class, so they do not fit the flare list.

## The next six

**5. Active region class, then CMEs.** NOAA's [daily region summaries](https://www.ngdc.noaa.gov/stp/space-weather/swpc-products/daily_reports/solar_region_summaries/) are small text files from 1996 to now, with area, McIntosh class and magnetic type. sunpy, already installed, can read them. Since 1996, 4,912 of 6,056 M and X flares have a region number, but only 37,559 of 80,651 flares do overall, so weak flares would often stay "unknown".

The [LASCO CME catalogue](https://cdaw.gsfc.nasa.gov/CME_list/UNIVERSAL_ver2/text_ver/univ_all.txt) is one 5 MB text file from 1996, currently ending in August 2026. It does not say which flare caused which CME. The usual rule is a time window plus a matching direction, so show "possible CME", with the time difference, not "eruptive". For flares it covers, a published list is better: [Li et al.](https://arxiv.org/abs/2007.08127) sorted 322 flares of M1 and above from 2010 to 2019.

**6. Hard X-rays outside the RHESSI years.** For flares before February 2002, EIT is the only instrument the site has.

- [Konus-Wind](http://www.ioffe.ru/LEA/kwsun/) sits far from Earth, so it has no nights and observes about 95% of the time. Its [trigger list](http://www.ioffe.ru/LEA/kwsun/KW_spectrum_times.txt) is one text file. Measured: 1,296 entries from 1995 on, 1,237 of them during a listed flare, 404 of those before RHESSI. Only strong flares trigger it, so this is a flag like RHESSI's, not coverage.
- The [Yohkoh flare catalogue](https://data.darts.isas.jaxa.jp/pub/yohkoh/YLA4ISAS/other_products.html) has a page for each month from October 1991 to December 2001. I did not check how easily the pages can be read by a program.

**7. AIA saturation.** AIA is marked as observing nearly every flare, but [saturation affects many flare images](https://arxiv.org/abs/1503.02302). The JSOC series has a count of saturated pixels (`NSATPIX`) and the exposure time. Measured for 193 Å in the 2014-03-29 flare: normal 2-second images had up to 25,975 saturated pixels, while the short ones between them had about 50 to 400. "Unsaturated images near the peak" would be a useful result. It costs more requests, because the site now asks for one image a minute.

**8. EOVSA radio.** Microwaves show the accelerated electrons, and the thesis asks for radio first. The [yearly lists](https://ovsa.njit.edu/wiki/index.php/2024) give date, time, class, position and links to data, with about 736 rows for 2024. They are wiki tables, so a change of layout would break the reader. Ask the team whether the new [data browser](https://ovsa.njit.edu/flarelist) has a download. It observes only in Californian daytime.

**9. DKIST.** The [dataset service](https://api.dkistdc.nso.edu/datasets/v1?pageSize=2) is the best fit to the current adapters of anything I tested: start, end, instrument, spectral lines and a box in arcsec as seen from Earth. Measured: 4,115 datasets from February 2022 to October 2026, but only 20 listed flares within 20 arcsec of a dataset's box (15 C, 5 M). Eight of those rely on approximate XRS positions. Worth adding for how rare and detailed the data is, not for the number.

**10. SPICE and EUI close-ups.** The [Solar Orbiter archive](https://soar.esac.esa.int/soar/) has public tables of each file's field of view, already converted to Earth's view (`soar.v_spice_fov`, 160,103 files; `soar.v_eui_hri_fov`, 952,657). That makes them possible, but the conversion is only reliable for flares seen from both sides, and times need the light travel correction. Do STIX first.

## Considered and not recommended now

| Candidate | Why not |
| --- | --- |
| ASO-S (HXI, LST, FMG) | Strong science: HXI and STIX are the [first hard X-ray imagers to operate together](https://link.springer.com/article/10.1007/s11207-024-02341-8). But I found only a [web search form](http://aso-s.pmo.ac.cn/sodc/dataArchive.jsp) and an "Event List" page, not a file a program can read. **Ask the team.** With a list, HXI would rank next to STIX: 1,961 M and X flares since November 2022. |
| TRACE | The Virtual Solar Observatory lists its images, but called one "full disk" and gave no pointing, although TRACE saw only part of the Sun. Needs its own catalogue, which I did not find. |
| SOHO CDS and SUMER | Times are listed, but no pointing came back for CDS. SUMER was not checked for pointing. |
| NuSTAR | [Its solar list](https://github.com/ianan/nsigh_all) has 38 campaigns, mostly aimed at quiet conditions. |
| Nobeyama (NoRH) | Its archive was closed for the New Year holiday, so unchecked. Would cover up to 62,767 flares to March 2020. Look again in January. |
| RibbonDB | [3,137 flares](https://solarmuri.ssl.berkeley.edu/~kazachenko/RibbonDB/) from 2010 to 2016, fixed since 2017. Good science and an easy CSV, but a link serves people nearly as well. Add if someone asks. |
| Temperature and emission measure | The [NJIT database](https://ar5iv.labs.arxiv.org/html/1702.02991) already calculates these. Doing it well needs careful background removal. |
| SEPs, white-light flares | I did not find a maintained, readable list that covers enough years. NASA's DONKI, which links flares, CMEs and SEPs, did not answer. |
| SUVI, SWAP, MDI, STEREO | Mostly full-Sun imagers. They add little beside AIA and EIT, except STEREO's viewpoint, which STIX covers better for now. Not researched in depth. |
| Aditya-L1, CHASE, PSP, NoRP, VLA, ALMA, LOFAR, SST, GST, DST | Not researched. My view is that ground-based and proposal-led telescopes would rarely match, as DKIST shows. |

## Making it easier to use

- **Links to the data** are the cheapest gain. The registry already gives a page for each IRIS and EIS observation (`parentUrl`).
- **The Zenodo DOI** is already on the roadmap. Do it after items 1 and 2, so that the first citable version has the better meaning of "observed".
- **A sunpy example** in the docs, going from the CSV to a data search, would do more than a new query service. The API already exists.

## What makes this site different

The [NJIT database](https://data.nas.nasa.gov/helio/portals/solarflares/webapp.html) already joins many flare lists, including Konus-Wind and NOAA's regions. My view: do not compete on the number of lists. This site's strength is saying how much of each flare each instrument covered, and items 1 to 3 build on that.

## Not verified

- The number of flares RHESSI will place after the backfill.
- The IRIS result beyond the two months above, and whether any slit crossed a ribbon.
- How quickly the STIX, Konus-Wind and EOVSA lists are updated in practice.
- Terms of use for each list, except that the STIX repository has a BSD 3-Clause licence. Check them before publishing results made from them.
- Items marked "not researched", and every effort estimate.
