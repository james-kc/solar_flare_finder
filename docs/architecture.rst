Architecture Overview
=====================

``solar_flare_finder`` is structured as a layered system with clear separation
between domain logic, data acquisition, orchestration, persistence, and external
interfaces.

This separation is intentional and designed to:

- Keep scientific logic independent of storage
- Allow new instruments to be added cleanly
- Make the pipeline reproducible and testable
- Enable future changes to the database or API without rewriting core logic


Project Structure
-----------------

The project is organised into the following top-level packages:

- ``core`` — Domain logic and scientific rules
- ``instruments`` — Instrument-specific data access and observation logic
- ``pipeline`` — Workflow orchestration
- ``storage`` — Database models and persistence
- ``web`` — External API (FastAPI)


Layer Responsibilities
----------------------

core
^^^^

**Purpose:** Domain logic and scientific meaning

The ``core`` package contains pure Python logic describing what a solar flare is
and how flare observations should be interpreted.

It must not depend on the database, SunPy, or web frameworks.

Typical contents include:

- Flare classification logic (GOES classes, ordering)
- Matching: whether an instrument observed a flare, and how much of it
- How many instruments were observing a flare together
- Time window logic (rise, peak, decay)
- Domain-level constants and metadata

If all I/O were removed, this package should still make sense.


instruments
^^^^^^^^^^^

**Purpose:** Instrument-specific data access and observation computation

The ``instruments`` package contains all knowledge of how individual instruments
observe solar flares.

Each instrument module is responsible for:

- Naming its mission, and stating when the instrument was operational
- Querying mission-specific data (e.g. via SunPy)
- Reporting when it was observing and where it pointed

Instruments do not decide whether a flare was observed. ``core.matching`` does
that in the same way for all of them.

Each instrument exposes a consistent interface, allowing the pipeline to treat
all instruments uniformly.

If a bug affects only one instrument, the fix should live here.


pipeline
^^^^^^^^

**Purpose:** Orchestration and workflow

The ``pipeline`` package coordinates the overall processing flow.

It defines *when* things happen, not *how* they work internally.

Responsibilities include:

- Creating flare records
- Triggering observation computations
- Persisting results to the database
- Handling retries and partial failures
- Backfilling slowly, from the newest month to the oldest, and leaving alone any
  server that refuses. ``instruments.sources`` keeps the wait for each server

The pipeline depends on ``core``, ``instruments``, and ``storage``.


storage
^^^^^^^

**Purpose:** Persistence and database schema

The ``storage`` package is the only place that interacts with SQL.

It contains:

- SQLAlchemy ORM models
- Database constraints and relationships
- Session and engine setup

This layer does not contain scientific logic and does not know how observation
statistics are computed.


web
^^^

**Purpose:** External interface (API)

The ``web`` package exposes project data via a FastAPI application.

Responsibilities include:

- Read-only access to flare and observation data
- Filtering, pagination, and serialization
- Pydantic schemas for API responses

The web layer depends on ``storage`` and reads the list of instruments. It does
not use the pipeline, except to download the light curves when a flare is first
opened.


Dependency Rules
----------------

The allowed dependency flow is strictly one-directional:

::

    core
    ↑
    instruments
    ↑
    pipeline
    ↑
    web

The ``storage`` package is used by ``pipeline`` and ``web``, but does not depend on
any project module except ``core``.

Disallowed dependencies include:

- ``core`` importing ``storage``
- ``storage`` importing ``instruments``
- ``instruments`` committing to the database


Design Rationale
----------------

This architecture ensures that:

- Scientific logic can evolve independently of storage
- New instruments can be added without modifying existing ones
- The pipeline can be rerun deterministically
- The database schema can change without rewriting computation code

This separation is critical for long-term maintainability and reproducibility.
