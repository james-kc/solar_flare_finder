# Solar Flare Finder

Which instruments were looking at each solar flare, and for how much of it.

## Language

**Observed**:
The instrument took data at some time between the flare's start and end, with the flare in its view. A single image is enough. It does not mean the data contains a usable signal.
_Avoid_: Detected, seen

**In the STIX flare list**:
The STIX team's science flare list names this flare. The list shows detections, not observing time, so it gives no share of the flare. A flare that is not in the list is unknown, which is different from "not observed".
_Avoid_: Observed by STIX, seen by STIX

**Hidden from STIX**:
The flare was on the far side of the Sun as seen from Solar Orbiter, by more than its position's error, so STIX could not have seen it and did not list it. Worked out from positions, and only when they are good enough. Flares near the edge stay unknown.
_Avoid_: Not observed by STIX, behind the Sun

**Unknown**:
The site cannot tell whether the instrument observed the flare, for example because its data has not been loaded or published.
_Avoid_: Not observed, missing

**Not observed**:
The instrument was operating during the flare, its archive covers that time, and it took no data with the flare in its view.
_Avoid_: Unknown

**Snapshot instrument**:
An instrument that takes separate images, so the share of the flare it covered is not meaningful.
_Avoid_: Imager (AIA is an imager, but is treated as continuous)

**Best observed**:
The order of flares by how many instruments observed them, then stronger and more recent flares first. EVE's parts count separately. An unknown result makes the number "at least", and flares that are not checked yet have no place in the order. STIX is not counted here, because its flare list shows detections, not observing time. A flare in STIX's list is marked as also in the list.
_Avoid_: Score, quality

**Viewpoint**:
The place an instrument sees the Sun from. Most are near Earth; an instrument elsewhere can only observe flares on the side of the Sun facing it.

**Mission**:
A spacecraft and all the instruments listed here that it carries, whether or not each is still operating. Its instruments are shown or hidden together: hidden only when none of them was operating for any flare in view.
_Avoid_: Satellite, group

**Backfill**:
Working out the missing results for past flares, newest first. It never replaces a result that is already there, unless the flare's position has changed.
_Avoid_: History load, full load

**Daily update**:
The job that refreshes the flare list and looks again at recent flares, because data arrives late.
_Avoid_: Backfill
