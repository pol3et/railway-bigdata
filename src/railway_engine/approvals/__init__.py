"""Saved-work proposals. Only the local-user API can accept them."""
from copy import deepcopy

from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.patches import digest


def chart_scope(execution):
    rows = execution.get('table', [])
    series = sorted({str(r['values']['geo']) for r in rows if r['values'].get('geo') is not None})
    periods = sorted({str(r['values']['period']) for r in rows if r['values'].get('period') is not None})
    return dict(series=series, period_from=periods[0] if periods else None, period_to=periods[-1] if periods else None)


def preview_change(before, after, execution, summary, previous=None, manifest_handle=None, *, include_scope=True):
    fields = ('title', 'view', 'steps', 'annotations')
    value = dict(base_version=before['version'], summary=summary,
                 before={k: deepcopy(before[k]) for k in fields},
                 after={k: deepcopy(after[k]) for k in fields},
                 before_rows=deepcopy((previous or {}).get('table', [])[:20]),
                 rows=deepcopy(execution['table'][:20]), row_count=len(execution['table']), manifest_handle=manifest_handle)
    if include_scope:
        value.update(before_scope=chart_scope(previous or {}), after_scope=chart_scope(execution))
    # Bind all rows and the complete specs, not just the bounded visible sample.
    value['sha256'] = digest([before, after, {k: v for k, v in execution.items() if k != 'durations_ms'}, value])
    return value


def propose(versions, context, request, preview):
    row = versions.store._call('serve.approval_propose', context, request, preview)
    return refusal(row)


def refusal(row):
    code = {'rejected': 'APPROVAL_REJECTED', 'expired': 'APPROVAL_EXPIRED'}.get(row['status'], 'APPROVAL_REQUIRED')
    return CalculationError(code,
        'Saved work was not changed. Review the before/after proposal in the report. '
        'Only a person can accept it; the agent cannot approve or execute it.',
        item_id=row['id']).as_dict()


def addition_preview(full, *, include_scope=True):
    before = deepcopy(full['spec'])
    before.update(version=0, title='No chart added to the report', steps=[], annotations=[])
    return preview_change(before, full['spec'], full['execution'], 'Add this chart to the saved report', include_scope=include_scope)


def propose_addition(versions, context, full):
    if not full.get('ok') or not versions.store._call('serve.approval_saved_report', context):
        return None
    request = dict(tool='report_add_widget', arguments=dict(widget_id=full['spec']['id'], version=full['spec']['version']), context=context)
    row = versions.store._call('serve.approval_propose', context, request, addition_preview(full))
    return None if row['applied_at'] else refusal(row)


def apply_accepted(connection, scope, proposal_id, *, versions=None):
    """Apply the frozen request once; a decision alone is never inferred from text."""
    from railway_engine.widgets.versions import WidgetVersions
    from railway_engine.tools.workspace.rendering import materialize
    from railway_engine.api.stream.widget_actions import stream_widget
    versions = versions or WidgetVersions(connection)
    with connection.transaction():
        row = versions.store._call('serve.approval_read', scope, proposal_id, False)
        versions._lock(row['request']['context'], 'widget:' + row['widget_id'])
        row = versions.store._call('serve.approval_read', scope, proposal_id, True)
        if row['reply'] is not None:
            return row['reply']
        if row['status'] != 'accepted':
            return CalculationError('APPROVAL_REQUIRED',
                f"Execution refused: proposal is {row['status']}; a person must accept the preview first.",
                item_id=proposal_id).as_dict()
        request = row['request']
        # Human acceptance is a new direct action, not revival of an expired model task.
        context = request['context'] | dict(origin='undo' if request['tool']=='widget_undo' else 'control', agent_run_id=None,
            tool_call_id=None, task_id=None, turn_id=None)
        preview_sha = row['preview']['sha256']
        if row['preview'].get('manifest_handle'):
            from railway_engine.tools.evidence.snapshot import load
            versions.manifest = load(connection, request['context'], row['preview']['manifest_handle'])
        if request['tool'] == 'report_add_widget':
            full = versions.read(context, row['widget_id'])
            if full['ok'] and full['spec']['version'] != request['arguments']['version']:
                return CalculationError('STALE_VERSION', 'The draft changed after it was proposed. Propose its current version again.').as_dict()
            if full['ok'] and addition_preview(full, include_scope='after_scope' in row['preview'])['sha256'] != preview_sha:
                return CalculationError('STALE_VERSION', 'The draft differs from the accepted preview.').as_dict()
        else:
            full = versions._safe(lambda: versions._edit(request['tool'], request['arguments'],
                                                        context, request, approval_preview=preview_sha,
                                                        approval_context=request['context'], preview_scope='after_scope' in row['preview']))
        if not full['ok']:
            return full
        full = materialize(versions, full, context)
        reply = dict(ok=True, widget=stream_widget(full), interaction=full['interaction'])
        versions.store._call('serve.approval_finish', scope, proposal_id, context, reply)
        return reply


class ApprovalService:
    def __init__(self, store):
        self.store = store

    def list(self, report_id):
        with self.store.connection() as db:
            return ServingStore(db)._call('serve.approval_list', self.store.scope, report_id)

    def decide(self, proposal_id, decision, preview_sha256):
        with self.store.connection() as db:
            row = ServingStore(db)._call('serve.approval_decide', self.store.scope, proposal_id, decision, preview_sha256)
        if row['status'] == 'accepted':
            return self.execute(proposal_id)
        return dict(ok=True, proposal=row)

    def execute(self, proposal_id):
        with self.store.workspace_connection() as db:
            return apply_accepted(db, self.store.scope, proposal_id)
