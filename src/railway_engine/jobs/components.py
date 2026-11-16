"""Child-local trusted ports. Never accept a connection/factory from job payloads."""

import os
from contextlib import ExitStack, contextmanager

import psycopg

from .runner import Jobs
from .worker import HandlerContext

DSNS = {
    "acq_writer": "RAIL_ACQ_WORKER_DATABASE_URL",
    "doc_writer": "RAIL_DOC_WORKER_DATABASE_URL",
    "review_writer": "RAIL_REVIEW_WORKER_DATABASE_URL",
}


@contextmanager
def handler_context(jobs, claim):
    from railway_engine.storage import Storage

    role = claim.processor["owner_role"]
    dsn = os.environ[DSNS[role]]
    with ExitStack() as resources:
        connection = resources.enter_context(psycopg.connect(dsn, autocommit=True))
        validate_connection(connection, role)
        ctx = HandlerContext(Jobs(dsn, backend=jobs.backend), claim)
        ctx.storage = Storage(os.environ["RAIL_RAW_ROOT"], connection)
        previous = os.environ.get("RAIL_DATABASE_URL")
        os.environ["RAIL_DATABASE_URL"] = dsn
        try:
            if role == "acq_writer":
                register_sources(connection)
            yield ctx
        finally:
            if previous is None:
                os.environ.pop("RAIL_DATABASE_URL", None)
            else:
                os.environ["RAIL_DATABASE_URL"] = previous


def register_sources(db):
    from railway_engine.acquisition.stats.service import source_specs
    from railway_engine.acquisition.stats.adapter import (
        StatisticsAdapter,
        continuations_for,
    )
    from railway_engine.acquisition.gateway.handlers import register_source
    from railway_engine.acquisition.stats.grouping import StatisticsGrouping
    from railway_engine.acquisition.projects.adapter import register

    for spec in source_specs():
        row = db.execute(
            "SELECT id FROM raw.source WHERE source_key=%s", (spec["source_key"],)
        ).fetchone()
        if row:
            source = str(row[0])
            register_source(
                source,
                StatisticsAdapter(source),
                spec,
                continuations=continuations_for(spec, source),
                grouping=StatisticsGrouping(spec, source),
            )
    for (source,) in db.execute(
        "SELECT id FROM raw.source WHERE source_key='cinea_portfolio'"
    ):
        register(str(source))


def validate_connection(db, role):
    from psycopg.rows import tuple_row

    with db.cursor(row_factory=tuple_row) as cursor:
        allowed = cursor.execute(
            "SELECT NOT rolsuper AND NOT pg_has_role(current_user,'data_owner','MEMBER') AND pg_has_role(current_user,'job_runner','USAGE') AND pg_has_role(current_user,%s,'USAGE') FROM pg_roles WHERE rolname=current_user",
            (role,),
        ).fetchone()
    if not allowed or not allowed[0]:
        raise PermissionError("worker requires scoped non-superuser capabilities")
