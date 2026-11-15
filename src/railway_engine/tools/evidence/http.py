"""Evidence MCP uses the same pinned, bounded private transport as workspace."""
from contextlib import contextmanager
import psycopg

from railway_engine.tools.workspace.http import PROTOCOL_VERSION, create_app as transport_app
from .service import EvidenceTools, TOOLS


def create_app(provider):
    return transport_app(provider, server_name="rail-evidence", service_type=EvidenceTools, tool_names=TOOLS)


def database_provider(database_url):
    @contextmanager
    def provider():
        with psycopg.connect(database_url, autocommit=True, connect_timeout=3) as connection, connection.transaction():
            connection.execute("SET LOCAL statement_timeout='3s'")
            connection.execute("SET LOCAL lock_timeout='3s'")
            yield EvidenceTools(connection)
    return provider
