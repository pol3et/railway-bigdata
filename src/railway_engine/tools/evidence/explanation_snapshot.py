"""Compose held documents with a saved widget's unchanged statistical pin."""
from copy import deepcopy

from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from .snapshot import guard, merge_identities, selected_widget, _persist
from .capture_refs import pack


def freeze_explanation(db, context, subject, *, expires_at, cancel=None):
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        guard(db, context, expires_at)
        if subject.series_ref is None:
            from railway_engine.statistics.types import StatisticsReadSpec
            from .scoped import read_statistics
            slots = StatisticsReadSpec(subject.metric_id, (subject.geo,), subject.period_from, subject.period_to,
                subject.frequency, subject.publisher_id, 'difference', (), '')
            prepared = read_statistics(db, context, slots, expires_at=expires_at, cancel=cancel)
            manifest = prepared['manifest']
            fragment = db.execute('SELECT agent_v.manifest_candidates(%s,%s,%s)',
                ('documents', context['source_asof'], context['system_asof'])).fetchone()[0]
            merge_identities(manifest, fragment)
            extra = dict(manifest=manifest, widget_selection={}, task_id=context['task_id'],
                snapshot_data=pack([prepared['catalogue'], prepared['captures']]), evidence_manifest_sha='0'*64)
            return _persist(db, context, manifest, prepared['observations'], extra, expires_at, cancel)
        ref = subject.series_ref
        pin = {k: ref[k] for k in ('widget_id', 'version', 'render_hash')}
        manifest = dict(version=2, source_asof=context['source_asof'], system_asof=context['system_asof'],
            catalogue={}, readings=[], captures=[], decisions=[], representations={}, selected_results=[])
        selection = selected_widget(db, context, pin, manifest)
        source = read_complete(ServingStore(db), context, ref['handle'])
        original = read_complete(ServingStore(db), context, source['render_tables']['manifest_handle'])
        if original['evidence_manifest_sha'] != source['evidence_manifest_sha']:
            raise CalculationError('SCOPE_MISMATCH', 'Saved statistics pin differs.')
        # Numeric identities/values/catalogue remain from the saved result. Only
        # document membership is added at the admitted current clocks.
        fragment = db.execute('SELECT agent_v.manifest_candidates(%s,%s,%s)',
            ('documents', context['source_asof'], context['system_asof'])).fetchone()[0]
        merge_identities(manifest, fragment)
        extra = deepcopy(original['render_tables'])
        extra.update(manifest=manifest, task_id=context['task_id'], widget_selection=selection)
        return _persist(db, context, manifest, original['data'], extra, expires_at, cancel)
