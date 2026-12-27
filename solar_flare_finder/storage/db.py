import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from .models import Base

DEFAULT_PATH = "data/flares.db"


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
    return sessionmaker(engine)
