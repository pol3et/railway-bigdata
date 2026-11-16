"""Configuration-only decoders, immutable compatibility and explicit replay."""
import hashlib
from pathlib import Path

import pytest

from railway_engine.acquisition.stats import parser
from tests.engine.A.oracle import MANIFEST, batch_bytes, capture, expected_bytes, metadata


def registry():
    from railway_engine.acquisition.stats import registry as module
    return module


def new_config():
    """Fourth tabular dataset; arbitrary extra axis and collision-prone codes."""
    config = registry().get_profile('sza0016').config
    config.update(dataset='station_counts', key_encoding='ordered-json/1',
                  population_note='Reporting stations', diagnostics=[],
                  numeric_locale='decimal-comma', flag_policy='publisher-flags/1')
    config['table'] = dict(encoding='utf-8-sig', delimiter=';', quotechar='"',
                           title_rows=[], header=['Year', 'Area', 'Operator', 'Count', 'Flag'])
    config['dimensions'] = [
        dict(name='freq', constant='A'), dict(name='unit', constant='COUNT'),
        dict(name='geo', column='Area'), dict(name='operator', column='Operator')]
    config['values'] = [dict(column='Count', dimensions={})]
    config['unit_multipliers'] = {'COUNT': '1'}
    config['flag_columns'] = ['Flag']
    config['locator']['key_columns'] = ['Year', 'Area', 'Operator']
    return config


def test_new_tabular_config_preserves_all_axes_tokens_and_resolves():
    r = registry()
    profile = r.Profile.from_config(new_config())
    data = 'Year;Area;Operator;Count;Flag\n2023;A.B;C;1 234,500;pe\n2023;A;B.C;:;C\n'.encode()
    batch = r.decode(data, None, profile)
    first, second = batch.cells
    assert list(first.dimensions) == ['freq', 'unit', 'geo', 'operator']
    assert first.series_key != second.series_key
    assert first.series_key.startswith('dims/1:')
    assert first.value_num == '1234.500'
    assert first.value_raw == '1 234,500'
    assert first.value_status == 'estimated_publisher'
    assert second.missing_reason == 'suppressed'
    assert second.flags == ['C', ':']
    assert batch.config_digest == profile.full_digest
    window = r.resolve(data, profile, first.locator, dict(rows_before=0, rows_after=1, columns=[]))
    assert window['rows'][0][window['focus']['c']] == '1 234,500'


@pytest.mark.parametrize('entry', MANIFEST['datasets'], ids=lambda e: e['dataset'])
def test_registry_legacy_and_frozen_oracles_independently_agree(entry, monkeypatch):
    r = registry()
    from railway_engine.acquisition.stats import legacy
    data = capture(entry)
    assert batch_bytes(legacy.parse_bytes(data, entry['dataset'])) == expected_bytes(entry)
    def forbidden(*args, **kwargs):
        raise AssertionError('candidate delegated to legacy decoder')
    monkeypatch.setattr(legacy, 'parse_bytes', forbidden)
    profile = r.get_profile(entry['dataset'])
    assert batch_bytes(r.decode(data, None, profile)) == expected_bytes(entry)
    assert batch_bytes(parser.parse_bytes(data, entry['dataset'])) == expected_bytes(entry)
    assert r.PROFILES.by_digest(profile.config_digest) == profile
    assert r.PROFILES.by_digest(profile.full_digest) == profile


def test_legacy_source_is_an_immutable_copy():
    from railway_engine.acquisition.stats import legacy
    assert hashlib.sha256(Path(legacy.__file__).read_bytes()).hexdigest() == '4889280bc38dba6fa8f08cf527d896de4bd08aff8b1d304be539cdcb22e1927a'


def test_freight_remains_byte_equal():
    from railway_engine.acquisition.stats import legacy
    data = (','.join(parser.HEADER) + '\nESTAT:RAIL_GO_TOTAL(1.0),x,A,THS_T,AT,2023,100.00,p,\n').encode()
    assert batch_bytes(parser.parse_bytes(data, 'rail_go_total')) == batch_bytes(legacy.parse_bytes(data, 'rail_go_total'))


def test_facade_constants_preserve_order_and_values():
    from railway_engine.acquisition.stats import legacy
    for name in ('DATASETS', 'POPULATION', 'UNITS'):
        assert list(getattr(parser, name).items()) == list(getattr(legacy, name).items())
    for name in ('VERSION', 'HEADER', 'NATIONAL_HEADER', 'NATIONAL_TITLE'):
        assert getattr(parser, name) == getattr(legacy, name)


def test_profile_copy_and_serialized_digest_replay_are_immutable():
    r = registry()
    profile = r.get_profile('sza0016')
    config = profile.config
    config['population_note'] = 'changed'
    changed = r.Profile.from_config(config)
    assert changed.config_digest == changed.full_digest != profile.config_digest
    assert changed.processor_version != profile.processor_version
    assert changed.config['key_encoding'] == 'ordered-json/1'
    assert profile.config['population_note'] == 'Interurban passenger transport'
    replay = r.ProfileRegistry([profile.config, changed.config])
    assert replay.by_digest(profile.config_digest) == profile
    assert replay.by_digest(changed.config_digest) == changed
    with pytest.raises(ValueError, match='ambiguous'):
        replay.get('sza0016')


@pytest.mark.parametrize('change', ['legacy_digest', 'expression', 'version', 'column', 'dimension', 'scale', 'monthly'])
def test_invalid_or_unqualified_profiles_are_rejected(change):
    r = registry()
    config = new_config()
    if change == 'legacy_digest': config['legacy_digest'] = '0' * 64
    elif change == 'expression': config['values'][0]['expression'] = '__import__("os")'
    elif change == 'version': config['decoder']['wire_version'] = 'xlsx'
    elif change == 'column': config['values'][0]['column'] = 'Missing'
    elif change == 'dimension': config['dimensions'].append(dict(name='geo', constant='HU'))
    elif change == 'scale': config['unit_multipliers']['COUNT'] = '0'
    elif change == 'monthly': config['period']['frequency'] = 'M'
    with pytest.raises(parser.SchemaDrift):
        r.Profile.from_config(config)


@pytest.mark.parametrize('row', ['2023;HU;X;1;?', '2023;HU;X;1;z', '2023;HU;X;NaN;',
                                  '2023-Q1;HU;X;1;', '2023;HU;X;1', '2023;HU;X;1;\n2023;HU;X;2;'])
def test_generic_invalid_rows_fail_closed(row):
    r = registry()
    with pytest.raises(parser.SchemaDrift):
        r.decode(('Year;Area;Operator;Count;Flag\n' + row + '\n').encode(), None,
                 r.Profile.from_config(new_config()))


def test_partial_does_not_expand_but_complete_does():
    r = registry()
    config = new_config()
    data = b'Year;Area;Operator;Count;Flag\n2020;HU;X;1;\n2022;AT;X;2;\n'
    partial = r.decode(data, None, r.Profile.from_config(config))
    assert len(partial.cells) == 2
    config['completeness'] = 'global-period-axis'
    profile = r.Profile.from_config(config)
    complete = r.decode(data, None, profile)
    assert len(complete.cells) == 6
    absent = next(c for c in complete.cells if c.locator['row_ordinal'] == 0)
    assert absent.value_raw is None
    with pytest.raises(ValueError, match='ROW_ABSENT'):
        r.resolve(data, profile, absent.locator, dict(rows_before=0, rows_after=0, columns=[]))


def test_metadata_is_hash_pinned_and_never_resolved_online():
    r = registry()
    entry = MANIFEST['datasets'][0]
    meta = next(e for e in MANIFEST['metadata'] if e['item_key'] == entry['dataset'] + ':structure')
    profile = r.get_profile(entry['dataset'])
    bundle = {meta['sha256']: metadata(meta)}
    assert batch_bytes(r.decode(capture(entry), bundle, profile)) == expected_bytes(entry)
    with pytest.raises(parser.SchemaDrift, match='metadata'):
        r.decode(capture(entry), {meta['sha256']: metadata(meta).replace(b'CL_FREQ', b'CHANGED', 1) + b' '}, profile)
    config = profile.config
    config['population_note'] = 'Revised'
    with pytest.raises(parser.SchemaDrift, match='metadata'):
        r.decode(capture(entry), None, r.Profile.from_config(config))


def test_override_cannot_bypass_dimension_codelist():
    r = registry()
    config = new_config()
    config['dimensions'][2]['codes'] = ['HU']
    config['values'][0]['dimensions'] = {'geo': 'XX'}
    with pytest.raises(parser.SchemaDrift, match='dimension code'):
        r.decode(b'Year;Area;Operator;Count;Flag\n2023;HU;X;1;\n', None, r.Profile.from_config(config))


def test_flags_accept_whitespace_and_keep_token_order():
    r = registry()
    batch = r.decode(b'Year;Area;Operator;Count;Flag\n2023;HU;X;1;b\tp b\n', None,
                     r.Profile.from_config(new_config()))
    assert batch.cells[0].flags == ['b', 'p']
    assert batch.cells[0].cell_flags == ['break']


def test_resolver_rejects_wrong_selector_kind():
    r = registry()
    profile = r.Profile.from_config(new_config())
    data = b'Year;Area;Operator;Count;Flag\n2023;HU;X;1;\n'
    locator = r.decode(data, None, profile).cells[0].locator | {'selector_type': 'sheet_cell'}
    with pytest.raises(parser.SchemaDrift, match='Locator'):
        r.resolve(data, profile, locator, dict(rows_before=0, rows_after=0, columns=[]))


def test_diagnostic_compares_consecutive_years_within_each_native_series():
    r = registry()
    config = new_config()
    config['diagnostics'] = [dict(type='consecutive-year-change', threshold='0.25', unit_order=['COUNT'])]
    batch = r.decode(b'Year;Area;Operator;Count;Flag\n2020;HU;X;10;\n2020;AT;X;100;\n2021;HU;X;20;\n2022;AT;X;1000;\n',
                     None, r.Profile.from_config(config))
    assert len(batch.diagnostics) == 1
    assert batch.diagnostics[0]['period'] == '2021'
    assert batch.diagnostics[0]['previous_value'] == '10'


def test_unchanged_v1_facade_refuses_revised_profile_until_job_binding(monkeypatch):
    r = registry()
    revised = r.get_profile('sza0016').config
    revised['population_note'] = 'Reviewed revision'
    profile = r.Profile.from_config(revised)
    monkeypatch.setattr(parser, 'get_profile', lambda dataset: profile)
    with pytest.raises(parser.SchemaDrift, match='profile-aware publication'):
        parser.configuration_digest('sza0016')
    with pytest.raises(parser.SchemaDrift, match='profile-aware publication'):
        parser.parse_bytes(b'not consulted', 'sza0016')


@pytest.mark.parametrize('entry', MANIFEST['datasets'], ids=lambda e: e['dataset'])
def test_explicit_registry_resolver_replays_every_frozen_locator(entry):
    from tests.engine.A.oracle import baseline
    r = registry()
    data, profile = capture(entry), r.get_profile(entry['dataset'])
    options = dict(rows_before=0, rows_after=0, columns=[])
    for cell in baseline(entry).cells:
        if cell.locator['row_ordinal']:
            window = r.resolve(data, profile, cell.locator, options)
            assert window['rows'][window['focus']['r']][window['focus']['c']] == cell.value_raw
        else:
            with pytest.raises(ValueError, match='ROW_ABSENT'):
                r.resolve(data, profile, cell.locator, options)
