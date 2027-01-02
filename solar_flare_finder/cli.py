import argparse
import logging
from datetime import datetime

from solar_flare_finder.core.utils import now
from solar_flare_finder.instruments import INSTRUMENTS
from solar_flare_finder.instruments.sources import slowly
from solar_flare_finder.pipeline import update as pipeline
from solar_flare_finder.pipeline.build_flare_list import (
    build_flare_list,
    update_positions,
    update_rhessi_positions,
)
from solar_flare_finder.storage.db import open_database


def main() -> None:
    parser = argparse.ArgumentParser(prog="solar-flare-finder")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("update", help="daily job: refresh the flare list and the last 90 days")

    flares = commands.add_parser("flares", help="load the flare list and positions")
    fill = commands.add_parser("backfill", help="fill in missing observations, slowly")
    fill.add_argument(
        "--instrument",
        choices=INSTRUMENTS,
        action="append",
        help="default: all, and HEK positions",
    )
    for command in (flares, fill):
        command.add_argument("--start", type=datetime.fromisoformat, default=datetime(1995, 1, 1))
        command.add_argument("--end", type=datetime.fromisoformat, default=now())

    reload = commands.add_parser(
        "reload-slits", help="add where the IRIS and EIS slits were, to results stored without it"
    )
    reload.add_argument("--start", type=datetime.fromisoformat, default=datetime(1995, 1, 1))
    reload.add_argument("--end", type=datetime.fromisoformat, default=now())

    export = commands.add_parser("export", help="write the whole catalogue as CSV")
    export.add_argument("file")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sessions = open_database()
    if args.command == "update":
        pipeline.update(sessions)
    elif args.command == "flares":
        with pipeline.recorded(sessions, "FLARES"), sessions() as session:
            logging.info("%d flares", build_flare_list(session))
        # A single file, so not slowly: if its server is down, that would wait for hours.
        with pipeline.recorded(sessions, "RHESSI_POSITIONS"), sessions() as session:
            logging.info("%d positions from RHESSI", update_rhessi_positions(session))
        with pipeline.recorded(sessions, "POSITIONS"), sessions() as session, slowly():
            logging.info("%d positions", update_positions(session, args.start, args.end))
    elif args.command == "backfill":
        pipeline.backfill(sessions, args.start, args.end, args.instrument)
    elif args.command == "reload-slits":
        pipeline.reload_slits(sessions, args.start, args.end)
    elif args.command == "export":
        from solar_flare_finder.web.filters import Search, csv_lines

        with open(args.file, "w", newline="") as file:
            file.writelines(csv_lines(sessions, Search()))


if __name__ == "__main__":
    main()
