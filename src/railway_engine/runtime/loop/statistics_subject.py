"""Subjects from checked output dimensions, including pairs and aggregates."""
from railway_engine.contracts.display_labels import GEO_LABELS


def subject(result, row, *, display=False):
    values = row['values']
    def label(value):
        return GEO_LABELS.get(value, value) if display else value
    if 'geo' in values:
        return label(values['geo'])
    if 'scope' in values:
        return values['scope']
    relation = result['render_tables'].get('pipeline_operation')
    join = {'geo_difference': ' minus ', 'ratio': ' divided by ', 'share': ' as share of '}.get(relation)
    if join and values.get('geo_left') and values.get('geo_right'):
        return label(values['geo_left']) + join + label(values['geo_right'])
    raise ValueError('Output subject is missing its checked dimensions.')
