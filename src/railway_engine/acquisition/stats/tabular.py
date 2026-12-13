"""Shared lexical CSV evaluator for tabular and SDMX CSV 1.0 profiles."""
import csv
import hashlib
import io
import itertools
import re
from collections import Counter
from decimal import Decimal

from .common import Batch, Cell, NativeCell, SchemaDrift, digest, map_profile_value, map_value, period_axis, period_range


def table(data, spec):
    config = spec.config['table']
    try:
        rows = list(csv.reader(io.StringIO(data.decode(config['encoding']), newline=''),
                               delimiter=config['delimiter'], quotechar=config['quotechar'], strict=True))
    except (UnicodeError, csv.Error) as exc:
        raise SchemaDrift('Publisher encoding or CSV changed') from exc
    titles, header = config['title_rows'], config['header']
    if rows[:len(titles)] != titles or rows[len(titles):len(titles) + 1] != [header]:
        raise SchemaDrift('Publisher title or column schema changed')
    rows = rows[len(titles) + 1:]
    if not rows or any(len(row) != len(header) for row in rows):
        raise SchemaDrift('Empty dataset or changed row width')
    return header, rows, config['encoding']


def _dimension(rule, row, overrides):
    value = overrides.get(rule['name'], rule['constant'] if 'constant' in rule else row[rule['column']])
    if not value or ('codes' in rule and value not in rule['codes']):
        raise SchemaDrift('Unknown dimension code')
    if rule.get('syntax') == 'geo-code' and not re.fullmatch(r'[A-Z][A-Z0-9_]{1,30}', value):
        raise SchemaDrift('Unknown geography encoding')
    return value


def decode(data, spec):
    config = spec.config
    header, rows, encoding = table(data, spec)
    cells, seen = [], set()
    counters = Counter(source_rows=len(rows), source_values=0, source_missing=0, absent_cells=0, flags_collected=1)
    header_digest = digest(header)
    period_column = config['period']['column']

    def locator(row, column, ordinal):
        return dict(selector_type='csv_cell', key={k: row[k] for k in config['locator']['key_columns']},
                    column=column, row_ordinal=ordinal, header_digest=header_digest, encoding=encoding)

    def append(dims, period, values, loc, attributes):
        cell_type = Cell if config['key_encoding'] == 'legacy-dot/1' else NativeCell
        cell = cell_type(dims, period, **values, attributes=attributes, locator=loc,
                         population_note=config['population_note'])
        cells.append(cell)

    # Remember raw series coordinates for complete-axis absent locators.
    series_rows = {}
    for ordinal, values in enumerate(rows, 1):
        row = dict(zip(header, values))
        if any(row[k] != v for k, v in config['expected_columns'].items()):
            raise SchemaDrift('Publisher constant column changed')
        period = row[period_column]
        period_range(period)
        if (len(period) == 4) != (config['period']['frequency'] == 'A'):
            raise SchemaDrift('Period differs from frequency')
        for emission in config['values']:
            dims = {rule['name']: _dimension(rule, row, emission['dimensions']) for rule in config['dimensions']}
            if dims['freq'] != config['period']['frequency'] or dims['unit'] not in config['unit_multipliers']:
                raise SchemaDrift('Unknown unit or frequency')
            key = tuple(dims.values()) + (period,)
            if key in seen:
                raise SchemaDrift('Duplicate series/period cell')
            seen.add(key)
            flags = ' '.join(row[c] for c in config['flag_columns'])
            if config['flag_policy'] == 'publisher-flags/1' and set(''.join(flags.lower().split())) - set('bpesfcz:'):
                raise SchemaDrift('Unknown publisher flag semantics: ' + flags)
            if config['flag_policy'] == 'publisher-flags/2':
                mapped = map_profile_value(row[emission['column']], flags, config['flag_rules'],
                                           national=config['numeric_locale'] == 'decimal-comma')
            else:
                mapped = map_value(row[emission['column']], flags, national=config['numeric_locale'] == 'decimal-comma')
            counters['source_values' if mapped['value_num'] is not None else 'source_missing'] += 1
            append(dims, period, mapped, locator(row, emission['column'], ordinal),
                   {c: row[c] for c in config['attribute_columns']})
            series_rows[cells[-1].series_key] = (dims, row, emission['column'])
    if config['completeness'] == 'global-period-axis':
        periods = period_axis(min(c.period for c in cells), max(c.period for c in cells))
        for dims, row, column in series_rows.values():
            for period in periods:
                if tuple(dims.values()) + (period,) in seen:
                    continue
                append(dict(dims), period, dict(value_num=None, value_raw=None, value_status=None,
                       missing_reason='not_observed', missing_detail='No row in complete publisher snapshot',
                       cell_flags=[], flags=[]), locator(row | {period_column: period}, column, 0), {'row_absent': True})
                counters['absent_cells'] += 1
    if config['source_rows'] == 'emitted-cells':
        counters['source_rows'] = len(rows) * len(config['values'])
    counters.update(observations=len(cells), not_applicable=sum(c.missing_reason == 'not_applicable' for c in cells),
                    gaps=sum(c.missing_reason == 'not_observed' for c in cells),
                    expected_cells=sum(c.missing_reason != 'not_applicable' for c in cells),
                    series=len({c.series_key for c in cells}), publisher_rows=len(rows))
    diagnostics = []
    for rule in config['diagnostics']:
        for unit in rule['unit_order']:
            # Never compare different geographies or other native axes.
            series = dict.fromkeys(c.series_key for c in cells if c.dimensions['unit'] == unit)
            for key in series:
                train = sorted((c for c in cells if c.series_key == key), key=lambda c: c.period)
                for old, new in itertools.pairwise(train):
                    if int(new.period) - int(old.period) == 1 and old.value_num and new.value_num:
                        before, after = Decimal(old.value_num), Decimal(new.value_num)
                        if before != 0 and abs(after - before) > abs(before) * Decimal(rule['threshold']):
                            diagnostics.append(dict(code='possible_break', period=new.period, series_key=new.series_key,
                                                    previous_value=old.value_num, value=new.value_num, locator=new.locator))
    return Batch(config['dataset'], hashlib.sha256(data).hexdigest(), len(data), cells,
                 dict(counters), diagnostics, spec.config_digest)


def resolve(data, spec, locator, options):
    header, rows, encoding = table(data, spec)
    if (locator['selector_type'] != 'csv_cell' or locator['header_digest'] != digest(header) or locator['encoding'] != encoding
            or locator['column'] not in [v['column'] for v in spec.config['values']]
            or set(locator['key']) != set(spec.config['locator']['key_columns'])):
        raise SchemaDrift('Locator does not match publisher profile')
    if locator['row_ordinal'] == 0:
        raise ValueError('ROW_ABSENT')
    matches = [i for i, row in enumerate(rows) if all(dict(zip(header, row)).get(k) == v for k, v in locator['key'].items())]
    if not matches:
        raise ValueError('ROW_ABSENT')
    if len(matches) != 1:
        raise ValueError('Publisher row is absent or not unique')
    focus = matches[0]
    if locator['row_ordinal'] != focus + 1:
        raise ValueError('Locator ordinal differs from key')
    columns = options['columns'] or header
    if not set(columns) <= set(header) or locator['column'] not in columns:
        raise ValueError('Window must include known columns and focused column')
    indexes = [header.index(c) for c in columns]
    start, end = max(0, focus - options['rows_before']), min(len(rows), focus + options['rows_after'] + 1)
    result = dict(header=columns, rows=[[row[i] for i in indexes] for row in rows[start:end]],
                focus=dict(r=focus - start, c=columns.index(locator['column'])),
                flags_legend={'b': 'Break in series', 'p': 'Provisional', 'e': 'Publisher estimate',
                              'C': 'Confidential', 'z': 'Not applicable'})
    if spec.config['flag_policy'] == 'publisher-flags/2':
        labels = {'observed':'Observed', 'provisional':'Provisional', 'estimated_publisher':'Publisher estimate',
                  'suppressed':'Confidential', 'not_observed':'Not observed', 'not_applicable':'Not applicable',
                  'not_yet_published':'Not yet published'}
        result['flags_legend'] = {
            code:rule.get('label', labels.get(rule['missing_reason'] or rule['value_status'], 'Publisher flag (retained)'))
            for code,rule in spec.config['flag_rules'].items()
        }
    return result
