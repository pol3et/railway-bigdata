"""Compose held documents with a saved widget's unchanged statistical pin."""
from copy import deepcopy
import json

from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from .snapshot import (guard, merge_identities, selected_widget, _persist, identity_count,
                       select_documents, document_admission_budget, MAX_IDENTITIES, MAX_METADATA_BYTES)
from .capture_refs import pack


def merge_explanation_documents(db, context, subject, manifest, extra):
    """Reserve the checked numeric pin first, then add a bounded held-document scope."""
    from railway_engine.contracts.display_labels import GEO_LABELS
    from railway_engine.documents.search.service import literal_query
    country=GEO_LABELS.get(subject.geo,subject.geo)
    terms=' '.join(filter(None,(country,subject.metric_id.replace('.',' ').replace('_',' '),
        subject.period_from,subject.period_to)))
    ranked=db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
        (context['source_asof'],context['system_asof'],terms,literal_query(terms))).fetchone()[0]
    hard=max(0,MAX_IDENTITIES-identity_count(manifest))
    reserve=(len(json.dumps(extra,ensure_ascii=False,default=str).encode('utf-8'))
             +len(json.dumps(manifest,ensure_ascii=False,default=str).encode('utf-8'))
             +len(json.dumps(ranked,ensure_ascii=False).encode('utf-8'))*3+16384)
    selected,receipt=select_documents(ranked,identity_budget=document_admission_budget(ranked,hard),
        metadata_budget=max(0,MAX_METADATA_BYTES-reserve))
    if selected:
        fragment=db.execute('SELECT agent_v.document_snapshot_candidates(%s,%s,%s::uuid[])',
            (context['source_asof'],context['system_asof'],selected)).fetchone()[0]
        merge_identities(manifest,fragment)
    receipt['search_scope']=selected
    extra['document_selection']=receipt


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
            extra = dict(manifest=manifest, widget_selection={}, task_id=context['task_id'],
                snapshot_data=pack([prepared['catalogue'], prepared['captures']]), evidence_manifest_sha='0'*64)
            merge_explanation_documents(db,context,subject,manifest,extra)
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
        extra = deepcopy(original['render_tables'])
        extra.update(manifest=manifest, task_id=context['task_id'], widget_selection=selection)
        merge_explanation_documents(db,context,subject,manifest,extra)
        return _persist(db, context, manifest, original['data'], extra, expires_at, cancel)
