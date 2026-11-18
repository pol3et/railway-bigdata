"""Read-only API presentation of catalogue metadata, including saved captures.

Evidence titles and widget specs remain frozen. Only exact registered publisher
identities are resolved; arbitrary prose and unknown titles are not interpreted.
"""
from copy import deepcopy
from functools import lru_cache

from railway_engine.catalogue.reference import reference_config
from railway_engine.widgets.presets.markers import MARKERS


@lru_cache(maxsize=1)
def dataset_titles():
    reference = reference_config()
    publishers = {s['id']: s['publisher_label'] for s in reference['sources']}
    return {(publishers[d['source_id']], d['publisher_code']): d['title']
            for d in reference['datasets']}


def source_title(source):
    return dataset_titles().get((source['publisher'], source['title']), source['title'])


def widget_labels(widget):
    result = deepcopy(widget)
    for cell in result['cells']:
        for citation in cell['citations']:
            citation['title'] = source_title(citation)
    return result


def answer_labels(answer):
    result = deepcopy(answer)
    for coverage in result['coverage']:
        for cell in (coverage.get('gap') or {}).get('cells', []):
            if not cell['missing_detail'] and cell['missing_reason']:
                cell['missing_detail'] = MARKERS[cell['missing_reason']]['label']
    return result
