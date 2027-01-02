import os
import time
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from .models import Base

DEFAULT_PATH = "data/flares.db"
LOCK_WAIT_SECONDS = 600  # how long start-up waits for another process's write to finish


def open_database(path: str | None = None) -> sessionmaker:
    """Open the database, creating it if needed, and return a session factory."""
    path = Path(path or os.environ.get("SFF_DATABASE", DEFAULT_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path}", connect_args={"timeout": 60})

    @event.listens_for(engine, "connect")
    def configure(connection, _):
        connection.execute("PRAGMA journal_mode=WAL")  # the site can read during an update
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    return sessionmaker(engine)


def add_missing_columns(engine, metadata=Base.metadata) -> None:
    """Add each column the models have and the database lacks. Never changes anything else.

    Only nullable columns can be added, because existing rows would have no value for them.
    """
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            _add_missing(engine, metadata)
            return
        except OperationalError as error:
            # Another process is writing. The busy timeout already waited, so try again.
            if "locked" not in str(error) and "busy" not in str(error):
                raise
            if time.monotonic() > deadline:
                raise
            time.sleep(5)


def _add_missing(engine, metadata) -> None:
    quote = engine.dialect.identifier_preparer.quote
    missing = []  # only reads, so a database that is up to date is never locked
    with engine.connect() as connection:
        for table in metadata.sorted_tables:
            existing = {
                row[1]
                for row in connection.exec_driver_sql(f"PRAGMA table_info({quote(table.name)})")
            }
            for column in table.columns:
                if column.name not in existing:
                    if not column.nullable or column.primary_key or column.unique:
                        raise RuntimeError(
                            f"Column {table.name}.{column.name} is missing and cannot be empty, "
                            "so it cannot be added automatically. Add it by hand, after a backup."
                        )
                    missing.append((table, column))

    for table, column in missing:
        # shortcut: foreign keys on a new column are not added, as none exists yet; add them by hand
        sql_type = column.type.compile(dialect=engine.dialect)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    f"ALTER TABLE {quote(table.name)} ADD COLUMN {quote(column.name)} {sql_type}"
                )
        except OperationalError as error:
            if "duplicate column name" not in str(error):  # another process added it first
                raise
        for index in table.indexes:  # an index on a new column is missing too
            if any(indexed is column for indexed in index.columns):
                try:
                    index.create(engine)
                except OperationalError as error:
                    if "already exists" not in str(error):
                        raise
