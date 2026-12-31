# Solar Flare Finder

Which instruments were looking at each solar flare, and for how much of it.

## Language

**Observed**:
The instrument took data at some time between the flare's start and end, with the flare in its view. A single image is enough. It does not mean the data contains a usable signal.
_Avoid_: Detected, seen

**Snapshot instrument**:
An instrument that takes separate images, so the share of the flare it covered is not meaningful.
_Avoid_: Imager (AIA is an imager, but is treated as continuous)

**Observing together**:
Taking data at the same moment, with the flare in view. EVE's parts count as one instrument, and a snapshot instrument counts for as long as its images are no more than two minutes apart.
_Avoid_: Simultaneous coverage, overlap

**Best observed**:
The order of flares by the most instruments observing together for at least half the flare, then by how much of the flare that lasted, then stronger and more recent flares first. An unknown result makes the number "at least", and flares that are not checked yet have no place in the order.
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
