from railway_engine.catalogue import Catalogue
from railway_engine.rules.facts import output_coverage
from .fixtures import ask, snapshot
from .safeguard_fixtures import compile_value


def test_rank_certificate_counts_missing_rows_that_remain_visible():
    value, data = ask(), snapshot()
    value['steps'] = [{'op':'select_point','period':'2015'}, {'op':'rank','order':'desc'}]
    value['outputs'] = [{'show':'step','step':1}]
    plan = compile_value(value, data, _options=False)
    coverage = output_coverage(plan, Catalogue(data))
    assert coverage['output_cells'] == 2
    assert coverage['usable_output_cells'] == 1
    assert coverage['missing'] == [dict(path='/outputs/0',geo='HU',period='2015',reason='not_observed')]


def test_top_n_excludes_unranked_missing_rows_from_display_count():
    value, data = ask(), snapshot()
    value['steps'] = [{'op':'select_point','period':'2015'}, {'op':'rank','order':'desc'}, {'op':'top_n','n':2}]
    value['outputs'] = [{'show':'step','step':2}]
    coverage = output_coverage(compile_value(value, data, _options=False), Catalogue(data))
    assert coverage['output_cells'] == coverage['usable_output_cells'] == 1
    assert coverage['missing'] == []
