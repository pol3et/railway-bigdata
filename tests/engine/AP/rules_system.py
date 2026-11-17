"""Real PostgreSQL execution receipt; all fixture numbers are synthetic."""
import argparse
import json
from pathlib import Path

import psycopg

from infra.containers.test_support import migrated_test_database
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import CompileError, apply_patch, compile_ask
from railway_engine.ask.execute import execute_pipeline
from .fixtures import Q1, Q2, TERRITORIES, ask, snapshot


def safeguard_cases():
    from .safeguard_fixtures import two_sources
    from .test_forbidden_totals import total_ask
    frequency = ask(); frequency['steps'][0]['from'] = '2010-Q1'
    index = ask(); index['steps'] = [{'op':'rescale.index_base','base_period':'2015'}]
    unknown = ask(); unknown['steps'] = [{'op':'invented'}]
    return [('units-and-definitions', two_sources(), Q1+' passenger kilometres'),
            ('frequency', frequency, Q1), ('endpoints', index, Q1),
            ('total', total_ask(), Q2), ('operation', unknown, Q1)]


def numeric(answer):
    # Durations and execution identity may change. Cells, flags, lineage and
    # citations must not change when only the safeguard policy changes.
    return dict(status=answer['status'], citations=answer['citations'], **{
        key: [{field: result[field] for field in
               ('table', 'columns', 'row_lineage', 'cell_lineage')}
              for result in answer[key]] for key in ('sources', 'steps', 'references')})


def run(phase, out):
    out.mkdir(parents=True, exist_ok=True)
    records, repairs, pins = {}, [], {}
    snap = snapshot()
    reference = ReferenceData(territories=TERRITORIES)
    with migrated_test_database({'AP', 'V'}, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url, autocommit=True) as connection:
            connection.execute('SET ROLE rail_step_runner')
            for number, question in ((1, Q1), (2, Q2)):
                value = ask(number)
                plan = compile_ask(value, snap, question=question, reference=reference)
                repeat = compile_ask(value, snap, question=question, reference=reference)
                assert plan.sha256 == repeat.sha256
                answer = execute_pipeline(plan, snap, connection)
                records[str(number)] = numeric(answer)
                pins[str(number)] = dict(pipeline=plan.sha256, rules=plan.rules_sha256,
                                         skill=getattr(plan, 'skill_sha256', None))
                for suffix, payload in (('ask', value), ('pipeline', plan.to_dict()), ('answer', answer)):
                    (out / f'{phase}-demo{number}-{suffix}.json').write_text(json.dumps(payload, indent=2, default=str)+'\n')
                for violation in plan.violations:
                    for option in violation['fix_options']:
                        repaired = compile_ask(apply_patch(value, option['patch']), snap,
                                               question=question, reference=reference, _options=False)
                        checked = execute_pipeline(repaired, snap, connection)
                        repairs.append(dict(demo=number, rule=violation['rule'], option=option,
                                            status=checked['status']))
            if phase == 'verify':
                proved = set()
                for label, value, question in safeguard_cases():
                    try:
                        compile_ask(value, snap, question=question, reference=reference)
                    except CompileError as exc:
                        violations = exc.violations
                    else:
                        raise AssertionError('Safeguard fixture was not blocked: '+label)
                    for violation in violations:
                        for option in violation['fix_options']:
                            repaired = compile_ask(apply_patch(value, option['patch']), snap,
                                                   question=question, reference=reference, _options=False)
                            assert repaired.sha256 == option['pipeline_sha256']
                            checked = execute_pipeline(repaired, snap, connection)
                            proved.add(violation['rule'])
                            repairs.append(dict(case=label, rule=violation['rule'], option=option,
                                                status=checked['status'], observed_cells=repaired.coverage['observed']))
                assert {'P-UNIT-1','P-FREQ-1','P-CMP-1','P-PER-2','P-GEO-1','P-OP-1'} <= proved
    if phase == 'baseline':
        (out / 'baseline.json').write_text(json.dumps(records, indent=2, default=str)+'\n')
        (out / 'baseline-pins.json').write_text(json.dumps(pins, indent=2)+'\n')
    else:
        assert records == json.loads((out / 'baseline.json').read_text())
        (out / 'pins.json').write_text(json.dumps(dict(old=json.loads((out / 'baseline-pins.json').read_text()), new=pins), indent=2)+'\n')
        (out / 'repairs.json').write_text(json.dumps(repairs, indent=2)+'\n')
    receipt = dict(phase=phase, synthetic=True, demos=2, numeric_citation_lineage_equal=phase=='verify',
                   deterministic_hashes=True, repairs_executed=len(repairs), database_removed=True)
    (out / ('system.json' if phase=='verify' else 'baseline-system.json')).write_text(json.dumps(receipt, indent=2)+'\n')
    print(json.dumps(receipt))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--phase', choices=('baseline', 'verify'), required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    run(args.phase, args.out)
