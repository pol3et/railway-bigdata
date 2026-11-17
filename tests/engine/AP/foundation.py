"""Foundation acceptance only. No runtime switch, persistence claim, or live data claim."""
import argparse
from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def save(out, name, value):
    (out / name).write_text(json.dumps(value, indent=2, default=str, ensure_ascii=False) + '\n')


def docker_dependencies(out):
    """Reuse pure-Python test packages read-only; never copy the shared venv."""
    import importlib.util
    volumes = []
    for name in ('pytest', '_pytest', 'pluggy', 'iniconfig', 'packaging', 'pygments'):
        path = Path(importlib.util.find_spec(name).origin).parent
        volumes.append(f'{path}:/test-deps/{name}:ro')
    path = Path(importlib.util.find_spec('py').origin)
    volumes.append(f'{path}:/test-deps/py.py:ro')
    save(out, 'compose.test-deps.json', {'services': {'runner': {'volumes': volumes}}})


def tests(case, out):
    selected = {
        'schemas': ['tests/engine/AP/test_wire.py', 'tests/engine/AP/test_recipes.py',
                    'tests/engine/AP/test_observation.py', 'tests/engine/RR/test_skill_v2.py'],
        'faults': ['tests/engine/G/test_planning.py', 'tests/engine/RL/test_planning_roles.py',
                   'tests/engine/AP/test_import_boundary.py'],
    }[case]
    command = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *selected]
    with (out / 'pytest.txt').open('w') as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    save(out, 'checks.json', dict(command=command, exit_code=result.returncode, case=case, synthetic=True))
    print((out / 'pytest.txt').read_text())
    if result.returncode: raise RuntimeError('Foundation smoke failed')


def system(out):
    import psycopg
    from infra.containers.test_support import migrated_test_database
    from railway_engine.ask.wire import plan_tools, encode_ask, decode_plan_call, planning_schema_sha256
    from railway_engine.ask.compile import compile_ask, CompileError
    from railway_engine.ask.execute import execute_pipeline, check_results
    from railway_engine.models.composition import scripted_profile, PLANNING_CRITICAL, record_matches
    from railway_engine.models.qualification import qualify
    from railway_engine.models.transport import build_request, normalize_response
    from railway_engine.skills.registry import load_registry
    from .fixtures import ask, snapshot, Q1, Q2

    snap = snapshot()
    registry = load_registry()
    records, pipelines, answers, requests = [], [], [], []
    with migrated_test_database({'DA', 'DB', 'DC', 'T', 'S', 'G', 'R', 'J'},
            'postgresql://postgres@127.0.0.1:55430/postgres') as database:
        with psycopg.connect(database, autocommit=True) as db:
            db.execute('SET ROLE rail_step_runner')
            assert not db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]
            for number in (1, 2):
                for adapter in ('chat', 'responses'):
                    profile = scripted_profile(); profile.adapter = adapter
                    arguments = dict(ask=encode_ask(ask(number)), patch=None, base_ref=None)
                    def probe(case, payload):
                        if case != 'forced_plan':
                            return dict(tool_call=dict(name=payload['name'], arguments={'ok': True}), observed=True,
                                        cost={'settled': 0}, attempt_id=str(uuid4()))
                        request = build_request(profile, [{'role': 'user', 'content': Q1 if number == 1 else Q2}],
                                                payload['tools'], None, None, 2048, payload['tool_choice'])
                        assert request['tool_choice'] == 'required' and request['parallel_tool_calls'] is False
                        requests.append(dict(adapter=adapter, tool_choice=request['tool_choice'], tool_count=len(request['tools'])))
                        call = dict(name='submit_plan', arguments=json.dumps(arguments))
                        raw = {'output': [{'type': 'function_call', **call}]} if adapter == 'responses' else {
                            'choices': [{'message': {'tool_calls': [{'function': call}]}}]}
                        return normalize_response(profile, raw) | {'cost': {'settled': 0}, 'attempt_id': str(uuid4())}
                    record = qualify(profile, probe, cases=PLANNING_CRITICAL)
                    assert record_matches(profile, record, planning=True)
                    records.append(record)
                    value = decode_plan_call('submit_plan', arguments)['ask']
                    pipeline = compile_ask(value, snap, question=Q1 if number == 1 else Q2)
                    answer = execute_pipeline(pipeline, snap, db)
                    check_results(pipeline, answer, snap)
                    if number == 1:
                        assert pipeline.coverage['expected'] == 12 and pipeline.coverage['observed'] == 11
                        rows = {r['values']['geo']: r for r in answer['steps'][0]['table']}
                        assert rows['HU']['cells']['percent_change']['value'] is None
                        # Independent oracle: fixture Austria goes from 100 to 105.
                        assert Decimal(rows['AT']['cells']['percent_change']['value']) == Decimal('5')
                    else:
                        rows = answer['steps'][1]['table']
                        assert len(rows) == 32 and {r['values']['geo'] for r in rows}.isdisjoint({'EU27_2020'})
                        assert sorted(int(r['values']['rank']) for r in rows) == list(range(1, 33))
                        assert next(r for r in rows if r['values']['geo'] == 'AT')['values']['rank'] == '32'
                    assert answer['citations']
                    changed = deepcopy(snap); changed['observations'][0]['value_num'] = '99999'
                    try: execute_pipeline(pipeline, changed, db)
                    except CompileError as exc: assert str(exc) == 'SNAPSHOT_MISMATCH'
                    else: raise AssertionError('Changed snapshot was accepted')
                    pipelines.append(pipeline.to_dict()); answers.append(answer)
    save(out, 'pins.json', dict(planning_schema_sha256=planning_schema_sha256(), skill_sha256=registry.skills['statistics'].pins_sha256,
        contracts=json.loads((ROOT / 'contracts/digest.json').read_text())['contract_digest']))
    save(out, 'qualifications.json', records)
    save(out, 'pipelines.json', pipelines)
    save(out, 'answers.json', answers)
    save(out, 'requests.json', requests)
    save(out, 'checks.json', dict(passed=True, runs=4, adapters=['chat', 'responses'],
        numeric_oracles=['11/12 cells; HU change null; AT change 5%', '32 ranks; AT rank 32; aggregates excluded'],
        mutated_snapshot_rejected=True, database_removed=True, fixtures='synthetic',
        runtime_ports_and_persistence='owned by b-ag2-ports; not exercised here'))
    print('SYSTEM PASS: 4 scripted qualification/decode/compile/execute runs; independent numeric checks; database removed')


def qualify_live(out, cap):
    """Exactly one gateway call, with owner-configured credentials and ledger caps."""
    if cap != 50000: raise ValueError('This lane is authorized for a 50000 micro-USD cap only')
    if os.environ.get('RAIL_HOSTED_ENV_FILE') != '<home>/orca/workspaces/railway-bigdata/main/local.env':
        raise ValueError('Use the owner-authorized hosted environment file')
    marker = Path.home() / 't9/README.md'
    if not marker.is_file(): raise ValueError('T9 marker missing')
    # Setup can fail before dispatch. Once dispatch starts, never retry it.
    if (out / 'attempt-started.json').exists(): raise ValueError('Live attempt already started')
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from infra.containers.test_support import migrated_test_database
    from railway_engine.models.composition import resolve_profile
    from railway_engine.models.settings import load_settings, rate_card_from_config, rate_card_path
    from railway_engine.models.qualification import GatewayProbe, qualify
    from railway_engine.models.gateway import Gateway
    from railway_engine.models.ledger import PostgresLedger
    from railway_engine.runtime.loop.host import admit, ModelStorage
    from railway_engine.db.serving import ServingStore
    environment = dict(os.environ)
    for key in ('RAIL_HOSTED_API_KEY', 'OPENAI_KEY', 'OPENAI_API_KEY'): environment.pop(key, None)
    profile = resolve_profile(environment, profile_name='hosted')
    if profile.reasoning_effort != 'low': raise ValueError('Only low effort is authorized')
    rate = rate_card_from_config(rate_card_path('hosted'), profile=profile)
    raw = Path.home() / 't9/<user>/data/RAILWAY/b-ag2-found/qualification'
    raw.mkdir(parents=True, exist_ok=True)
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as database:
        with psycopg.connect(database, autocommit=True) as db:
            keys = list(rate)
            db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(
                sql.SQL(',').join(map(sql.Identifier, keys)), sql.SQL(',').join(sql.Placeholder() for _ in keys)), list(rate.values()))
            ctx = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]),
                conversation_id=None, agent_run_id=None, task_id=None, turn_id=None, tool_call_id=None,
                idempotency_key=str(uuid4()), origin='chat', base_version=None, task=None, source_asof=None, system_asof=None)
            ctx['conversation_id'] = str(ServingStore(db).create_conversation(ctx, 'Planning qualification'))
            ctx, _, _ = admit(db, ctx, 'Qualify strict statistics plan', str(uuid4()))
            source = str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        url = make_conninfo(database, options='-c role=rail_agent_writer')
        with psycopg.connect(url, autocommit=True) as scoped:
            assert not scoped.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]
            gateway = Gateway(PostgresLedger(url), ModelStorage(raw, scoped, mount_marker=marker), load_settings(), profile,
                workspace_id=ctx['workspace_id'], source_id=source, budget_limits=dict(budget_scope='b-ag2-found-' + uuid4().hex,
                    scope_cap_micro_usd=cap, run_cap_micro_usd=cap))
            probe = GatewayProbe(gateway, {'kind': 'agent', 'agent_run_id': ctx['agent_run_id']},
                                 deadline=time.monotonic() + 90, max_output_tokens=2048)
            with (out / 'attempt-started.json').open('x') as stream:
                json.dump(dict(cap_micro_usd=cap, calls=1), stream)
            record = qualify(profile, probe, cases=['forced_plan'], fail_fast=True)
            save(out, 'qualification.json', record)
        with psycopg.connect(database, autocommit=True) as db:
            calls = db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s', (ctx['agent_run_id'],)).fetchone()[0]
            entries = db.execute('SELECT kind, amount_micro_usd FROM ops.spend_entry WHERE agent_run_id=%s', (ctx['agent_run_id'],)).fetchall()
        settlements = [amount for kind, amount in entries if kind == 'settlement']
        settled = sum(settlements) if settlements else None
        save(out, 'ledger.json', dict(agent_run_id=ctx['agent_run_id'], model_calls=calls, entries=entries,
            settled_micro_usd=settled, cap_micro_usd=cap, database_removed_on_exit=True))
        assert calls == 1 and settled is not None and 0 <= settled <= cap
        assert record['outcomes']['forced_plan'] is True
        assert record['measurements'][0]['cost']['settled'] == settled
    print('LIVE PASS: one hosted forced_plan qualification; ledger settlement ' + str(settled) + ' micro-USD')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', required=True, choices=['docker-deps', 'schemas', 'faults', 'system', 'qualify-live'])
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--cap-micro-usd', type=int, default=50000)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.case == 'docker-deps': docker_dependencies(args.out)
    elif args.case in ('schemas', 'faults'): tests(args.case, args.out)
    elif args.case == 'system': system(args.out)
    else: qualify_live(args.out, args.cap_micro_usd)


if __name__ == '__main__': main()
