import sqlite3

import pytest
from sqlalchemy import (
    Column,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    inspect,
    text,
)

from solar_flare_finder.storage.db import add_missing_columns, open_database


def columns(path, table):
    with sqlite3.connect(path) as db:
        return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def test_old_database_gains_the_new_column_and_keeps_its_rows(tmp_path):
    path = tmp_path / "old.db"
    open_database(path)
    with sqlite3.connect(path) as db:  # make the database as it was before the column existed
        db.execute("ALTER TABLE instrument_observations DROP COLUMN images")
        db.execute(
            "INSERT INTO flares (id, flare_start, flare_peak, class, class_letter, class_mag, "
            "peak_flux, provisional) VALUES "
            "(1, '2013-01-01', '2013-01-01', 'C1.0', 'C', 1.0, 1e-6, 0)"
        )
        db.execute(
            "INSERT INTO instrument_observations (flare_id, instrument, status) "
            "VALUES (1, 'AIA', 'observed')"
        )
    assert "images" not in columns(path, "instrument_observations")

    open_database(path)

    assert "images" in columns(path, "instrument_observations")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT flare_id, instrument, status, images FROM instrument_observations"
        ).fetchall() == [(1, "AIA", "observed", None)]


def test_nothing_to_add_takes_no_write_lock(tmp_path):
    path = tmp_path / "flares.db"
    open_database(path)
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # another process is writing
    try:
        sessions = open_database(path)  # must not wait for the lock
        assert sessions is not None
    finally:
        writer.execute("ROLLBACK")
        writer.close()


def test_missing_column_that_cannot_be_empty_stops_with_a_clear_error(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY)"))
    metadata = MetaData()
    Table(
        "t",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("must", String, nullable=False),
    )

    with pytest.raises(RuntimeError, match="t.must is missing and cannot be empty"):
        add_missing_columns(engine, metadata)
    assert "must" not in {c["name"] for c in inspect(engine).get_columns("t")}


def test_new_indexed_column_gets_its_index(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'x.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY)"))
    metadata = MetaData()
    table = Table("t", metadata, Column("id", Integer, primary_key=True), Column("note", String))
    Index("ix_t_note", table.c.note)

    add_missing_columns(engine, metadata)

    assert "note" in {c["name"] for c in inspect(engine).get_columns("t")}
    assert "ix_t_note" in {i["name"] for i in inspect(engine).get_indexes("t")}
