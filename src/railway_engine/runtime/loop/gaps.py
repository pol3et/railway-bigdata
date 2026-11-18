"""Typed missing-cell groups, with exact details retained for inspection."""
from collections import OrderedDict
from copy import deepcopy

from railway_engine.catalogue.service import CatalogueError, periods
from railway_engine.contracts.display_labels import GEO_LABELS
from .measures import subject as result_subject, measure


def period_ranges(values, frequency):
    ranges = []
    for period in sorted(set(values)):
        consecutive = False
        if ranges:
            try:
                consecutive = len(periods(frequency, ranges[-1]['to'], period)) == 2
            except CatalogueError:
                pass  # Unknown period shapes stay separate; never bridge a gap.
        if consecutive:
            ranges[-1]['to'] = period
        else:
            ranges.append({'from': period, 'to': period})
    return ranges


def gap_coverage(pipeline, results):
    sources = {s['id']: s for s in getattr(pipeline, 'sources', ())}
    groups = OrderedDict()

    def metadata(source, result=None, *, native=False):
        extra = result['render_tables'] if result else {}
        label = extra.get('base_label', extra.get('label', source.get('metric_id', 'Statistics')))
        return dict(metric_id=source.get('metric_id', extra.get('label', 'Statistics')),
            metric_label=measure(result)['label'] if result and not native else label,
            binding_id=source.get('binding_id'), binding_version_id=source.get('binding_version_id'),
            publisher=extra.get('binding', {}).get('publisher_label') or source.get('publisher_id') or 'The publisher',
            frequency=source.get('frequency', getattr(pipeline, 'frequency', None)))

    def add(meta, geo, period, field, reason, detail=None, flags=(), handle=None, row_id=None):
        # Partial is a typed cell flag. Free-text detail is never classified.
        group_reason = reason or ('incomplete_period' if 'partial' in flags else 'not_observed')
        key = (meta['metric_id'], geo, meta['binding_id'], meta['binding_version_id'], meta['frequency'], group_reason, meta['metric_label'])
        group = groups.setdefault(key, dict(version='statistics-gap/1', **meta, geo=geo,
            missing_reason=group_reason, ranges=[], cells=[]))
        group['cells'].append(dict(period=period, field=field, handle=handle, row_id=row_id,
            missing_reason=reason, missing_detail=detail, cell_flags=list(flags)))

    # Output metadata supplies human labels for source gaps even when only a
    # derived output is selected. The compiler's source identity remains primary.
    for gap in pipeline.coverage['missing']:
        source = sources.get(gap['path'].removeprefix('/sources/'), {})
        result = next((r for r in results if source.get('binding_id') is not None
            and r['render_tables']['source_metadata'].get('binding_id') == source['binding_id']), None)
        add(metadata(source, result, native=True), gap['geo'], gap['period'], 'value', gap['reason'])
    for result in results:
        extra = result['render_tables']
        meta = metadata(extra['source_metadata'], result)
        # The claim projection may use only a primary value or a rank. Details
        # account for every numeric field in the saved output, including inputs.
        fields = [c['name'] for c in result['columns'] if c['data_type'] == 'decimal']
        for row in result['data']:
            for field in fields:
                cell = row['cells'].get(field)
                if cell is None:
                    continue
                if cell['value'] is not None and 'partial' not in cell['cell_flags']:
                    continue
                geo, period = row['values'].get('geo', result_subject(row['values'])), row['values']['period']
                # Replace only the corresponding native compiler placeholder;
                # distinct output cells and fields always remain inspectable.
                if result['kind'] == 'stats_query':
                    for key, group in groups.items():
                        if key[:5] == (meta['metric_id'], geo, meta['binding_id'], meta['binding_version_id'], meta['frequency']):
                            group['cells'] = [c for c in group['cells'] if not
                                (c['handle'] is None and c['period'] == period and c['field'] == field)]
                add(meta, geo, period, field, cell['missing_reason'], cell['missing_detail'],
                    cell['cell_flags'], result['handle'], row['row_id'])

    coverage = []
    for group in groups.values():
        if not group['cells']:
            continue
        group['cells'].sort(key=lambda c: (c['period'], c['field'], c['handle'] or '', c['row_id'] or ''))
        group['ranges'] = period_ranges([c['period'] for c in group['cells']], group['frequency'])
        span = ', '.join(r['from'] if r['from'] == r['to'] else r['from']+'–'+r['to'] for r in group['ranges'])
        place = GEO_LABELS.get(group['geo'], group['geo'])
        subject = f"{place}'s {group['metric_label']} values"
        reason = group['missing_reason']
        detail = {
            'suppressed': f"{group['publisher']} withheld (suppressed) {subject}",
            'not_observed': f"{subject} are not observed in the held data",
            'not_applicable': f"{subject} are marked not applicable",
            'not_covered': f"{subject} are outside the source's coverage",
            'not_yet_published': f"{subject} have not yet been published",
            'outside_span': f"{subject} are outside the available period span",
            'not_known_at_date': f"{subject} were not known at the selected date",
            'source_failed': f"The source for {subject} could not be read",
            'undefined_calculation': f"{subject} could not be calculated from the available inputs",
            'undefined_precision': f"{subject} have undefined calculation precision",
            'below_coverage_floor': f"{subject} do not meet the required coverage",
            'incomplete_period': f"{subject} cover incomplete publisher periods",
        }[reason]
        if reason == 'suppressed' and any(r['kind'] == 'analysis'
                and any(c['handle'] == r['handle'] for c in group['cells']) for r in results):
            detail = f"{subject} could not be calculated because {group['publisher']} withheld (suppressed) input values"
        if reason == 'incomplete_period' and any(
                measure(r)['timing'] == 'window'
                and any(c['handle'] == r['handle'] for c in group['cells']) for r in results):
            detail = f"{subject} have incomplete rolling windows; the calculation needs all periods in each window"
        # The full ranges/cells are retained even if a very disjoint summary
        # exceeds the prose contract. Nothing is silently dropped.
        sentence = detail + ' for ' + span + '.'
        if len(sentence) > 2000:
            sentence = detail + '. See all periods in Missing values and reasons.'
        state = reason if reason in ('not_observed', 'not_covered', 'source_failed', 'not_known_at_date') else 'partial'
        coverage.append(dict(scope=f"{group['metric_label']} · {place}", state=state,
            detail=sentence, fetch_candidates=[], gap=deepcopy(group)))
    return coverage
