#!/bin/sh
# web: serve the site. daily: update and back up once a day.
# Anything else is passed to the command line tool, such as "backfill".
set -e

case "$1" in
web)
    exec uvicorn solar_flare_finder.web.app:app --host 0.0.0.0 --port 8000
    ;;
daily)
    while true; do
        solar-flare-finder update || echo "Update failed, trying again tomorrow"
        # A plain copy could be broken by a write, so use SQLite's own backup.
        python -c "
import os, sqlite3
path = os.environ['SFF_DATABASE']
new = path + '.backup.new'
with sqlite3.connect(path) as a, sqlite3.connect(new) as b:
    a.backup(b)
os.replace(new, path + '.backup')
" || echo "Backup failed"
        sleep 86400
    done
    ;;
*)
    exec solar-flare-finder "$@"
    ;;
esac
