#!/bin/bash
# Installs the newest version of main, if its tests passed on GitHub. Goes back to the
# previous version if the site does not work afterwards. Also does the first installation.
#
# In /opt/solar-flare-finder: repo is a clone, releases has a folder for each version,
# current points to the one in use, and data is never touched.
set -euo pipefail
cd /opt/solar-flare-finder

RUNS=https://api.github.com/repos/james-kc/solar_flare_finder/actions/workflows/tests.yml/runs
SITE=http://127.0.0.1:8000

git -C repo fetch -q origin main
new=$(git -C repo rev-parse FETCH_HEAD)
old=$(readlink current || true)
[[ $old == "releases/$new" ]] && exit 0
[[ -e failed && $(<failed) == "$new" ]] && exit 0 # wait for a newer version

passed=$(curl -fsS -m 30 "$RUNS?head_sha=$new&branch=main&event=push" | python3 -c '
import json, sys
print(any(r["conclusion"] == "success" for r in json.load(sys.stdin)["workflow_runs"]))')
if [[ $passed != True ]]; then
    echo "The tests for $new have not passed, or not yet"
    exit 0
fi

echo "Installing $new"
release=releases/$new
rm -rf "$release" # left over if an earlier attempt was interrupted
mkdir -p "$release"
git -C repo archive "$new" | tar -x -C "$release"
python3 -m venv "$release/.venv"
"$release/.venv/bin/pip" install -q -r "$release/docker/requirements.txt"
"$release/.venv/bin/pip" install -q --no-deps "./$release"

status() {
    curl -s -m 20 -o /dev/null -w '%{http_code}' "$SITE$1" || true
}

# The daily job is not restarted: it uses the new version the next time it runs.
use() {
    ln -sfn "$1" current.new
    mv -T current.new current
    systemctl restart solar-flare-finder@web
}

works() {
    local flare page
    for _ in {1..30}; do
        [[ $(status /) == 200 ]] && break
        sleep 2
    done
    flare=$(curl -s -m 20 "$SITE/" | grep -om1 '/flares/[0-9]\+' || true)
    for page in / /about /api/instruments $flare; do
        [[ $(status "$page") == 200 ]] || return 1
    done
    # It also fails when the flare list is out of date, which is not the new version's fault.
    [[ $health != 200 || $(status /health) == 200 ]]
}

health=$(status /health)
use "$release"
if works; then
    echo "Now running $new"
    # Only if it is running. An older version can be deleted below while it is still in use.
    systemctl try-restart solar-flare-finder-backfill || true
    for folder in releases/*; do
        [[ $folder == "$release" || $folder == "$old" ]] || rm -rf "$folder"
    done
    exit 0
fi

echo "$new" >failed
if [[ $old ]]; then
    echo "The site does not work with $new, going back to $old"
    use "$old"
    if works; then echo "The site is back"; else echo "The site is still down"; fi
else
    echo "The site does not work. Fix the cause, delete the file named failed and run this again"
fi
exit 1
