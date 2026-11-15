"""Scoped database calls. The caller owns the transaction and role connection.

Scope is trusted RequestContext supplied by the host, never model arguments.
No method commits, changes roles, reads credentials or recomputes saved results.
"""
from collections.abc import Mapping
from typing import Any
from psycopg import sql
from psycopg.types.json import Jsonb


class ServingStore:
    def __init__(self, connection):
        self.connection = connection

    def _call(self, name: str, *args: Any):
        query = sql.SQL("SELECT {}({})").format(
            sql.Identifier(*name.split(".")),
            sql.SQL(",").join(sql.Placeholder() for _ in args),
        )
        values = tuple(Jsonb(dict(v)) if isinstance(v, Mapping) else
                       Jsonb(v) if isinstance(v, list) else v for v in args)
        return self.connection.execute(query, values).fetchone()[0]

    def save_result(self, context, payload, lineage):
        return self._call("serve.save_result", context, payload, lineage)

    def read_result(self, context, handle, offset=0, limit=10000):
        return self._call("serve.read_result", context, handle, offset, limit)

    def result_lineage(self, context, handle):
        return self._call("serve.result_lineage", context, handle)

    def create_widget(self, context, title):
        return self._call("serve.create_widget", context, title)

    def append_widget_version(self, context, widget_id, base_version, payload):
        return self._call("serve.append_widget_version", context, widget_id, base_version, payload)

    def read_widget(self, context, widget_id, version=None):
        return self._call("serve.read_widget", context, widget_id, version)

    def create_report(self, context, title):
        return self._call("serve.create_report", context, title)

    def save_report_version(self, context, report_id, base_version, payload, items):
        return self._call("serve.save_report_version", context, report_id, base_version, payload, items)

    def read_report(self, context, report_id, version=None):
        return self._call("serve.read_report", context, report_id, version)

    def create_conversation(self, context, title):
        return self._call("conv.create_conversation", context, title)

    def append_message(self, context, payload):
        return self._call("conv.append_message", context, payload)

    def append_user_message(self, context, payload):
        return self._call("conv.append_user_message", context, payload)

    def start_run(self, context, payload):
        return self._call("conv.start_run", context, payload)

    def finish_run(self, context, run_id, payload):
        return self._call("conv.finish_run", context, run_id, payload)

    def record_tool_call(self, context, payload):
        return self._call("conv.record_tool_call", context, payload)

    def record_signal(self, context, payload):
        return self._call("conv.record_signal", context, payload)

    def record_feedback(self, context, payload):
        return self._call("conv.record_feedback", context, payload)

    def request_fetch(self, context, link_id, request_id, reason=None):
        return self._call("acq.request_fetch", context, link_id, request_id, reason)

    def fetch_status(self, context, request_id):
        return self._call("acq.fetch_status", context, request_id)
