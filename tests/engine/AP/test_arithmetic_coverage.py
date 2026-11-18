from railway_engine.ask.arithmetic import output_coverage
from railway_engine.catalogue import Catalogue
from .fixtures import snapshot
from .test_arithmetic_compile import compile_steps


def test_coverage_counts_dependent_window_gaps():
    p=compile_steps([{'op':'window','fn':'mean','size':3,'missing':'complete'}])
    cov=output_coverage(p,Catalogue(snapshot()))
    assert cov['output_cells']==12
    assert cov['usable_output_cells']==7
    assert len(cov['missing'])==5


def test_coverage_detects_empty_filter_output_and_no_repair_can_offer_it():
    p=compile_steps([{'op':'filter','field':'value','cmp':'gt','values':['9999999999'],'origin':{'heard':'above 1'}}])
    cov=output_coverage(p,Catalogue(snapshot()))
    assert cov['output_cells']==0 and not cov['usable']


def test_coverage_native_selection_and_rollup_use_per_source_frequency():
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from .test_arithmetic_compile import annual_quarterly_ask, POLICY
    from .arithmetic_fixtures import arithmetic_snapshot
    from .fixtures import TERRITORIES
    snap=arithmetic_snapshot()
    p=compile_ask(annual_quarterly_ask(),snap,question='hungurary 2023 quarters',trusted_context={'metric':['rail.passenger_km']},reference=ReferenceData(territories=TERRITORIES),skill=POLICY)
    cov=output_coverage(p,Catalogue(snap))
    assert cov['output_cells']==2 and cov['usable_output_cells']==2
