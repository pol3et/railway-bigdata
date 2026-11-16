"""Evidence MCP uses the same pinned, bounded private transport as workspace."""
from contextlib import asynccontextmanager, contextmanager
import psycopg
import os

from railway_engine.tools.workspace.http import PROTOCOL_VERSION, create_app as transport_app
from .service import EvidenceTools, TOOLS


def create_app(provider):
    app=transport_app(provider, server_name="rail-evidence", service_type=EvidenceTools, tool_names=TOOLS)
    if hasattr(provider,'close'):
        inner=app.router.lifespan_context
        @asynccontextmanager
        async def lifespan(application):
            try:
                async with inner(application) as state:
                    yield state
            finally:
                provider.close()
        app.router.lifespan_context=lifespan
    return app


def database_provider(database_url):
    from .embedding_worker import QueryPool
    pool=QueryPool(os.environ['RAIL_MODEL_CACHE_ROOT']) if os.environ.get('RAIL_MODEL_CACHE_ROOT') else None
    @contextmanager
    def provider():
        with psycopg.connect(database_url, autocommit=True, connect_timeout=3) as connection:
            connection.execute("SET statement_timeout='3s'")
            connection.execute("SET lock_timeout='3s'")
            yield EvidenceTools(connection,query_pool=pool)
    if pool:provider.close=pool.close
    return provider
