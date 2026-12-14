"""Synthetic data only: never load a held-out answer key in this suite."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

from railway_engine.evaluation.judge.contracts import validate_verdict, external_path
from railway_engine.evaluation.judge.prompt import make_prompt
from railway_engine.evaluation.judge.grading import grade_items, join_results, load_run
from railway_engine.evaluation.judge.agreement import agreement, confusion_metrics
from railway_engine.evaluation.judge.bundle import sample_items, build_bundle, write_bundle
from railway_engine.evaluation.judge.model import ModelCLI, ModelUnavailable, independent


VERDICT = dict(correctness='wrong', behaviour='not_held', support='no', reason='The answer omits the requested value.')


def fixture_run(tmp_path):
    items, mapping, cases = [], {}, {}
    for a in ('a', 'b'):
        for f in ('lookup', 'chart'):
            for n in range(4):
                ident = f'{a}-{f}-{n}'
                case = f'{f}-{n}'
                items.append(dict(id=ident, question='Give the fictional value.', expected=dict(kind='value', targets=[dict(id='v', value='17', unit='units')]), sources={}, gold_sources=[], answer=dict(status='partial', claims=[], coverage=[dict(detail='No value held.')], limitations=[]), checked_values={}, checked_evidence={}, checked_quotes={}, rubric={}, input_context=None))
                mapping[ident] = dict(arm=a, case_id=case, run_id=ident)
                cases[case] = dict(case_id=case, category=f, language='en')
    return items, mapping, cases


def test_verdict_schema():
    validate_verdict(VERDICT)
    for patch in ({'correctness': 'excellent'}, {'reason': ''}, {'reason': 'one\ntwo'}, {'arm': 'a'}, {'support': 'no_citation'}):
        with pytest.raises(ValidationError):
            validate_verdict(dict(VERDICT, **patch))


def test_prompt_allowlist_and_blinding(tmp_path):
    item = fixture_run(tmp_path)[0][0]
    item.update(arm='secret-arm', model='secret-vendor', system='secret-system')
    item['input_context'] = {'profile': 'secret-profile', 'question': 'Earlier question'}
    prompt = make_prompt(item)
    for secret in ('secret-arm', 'secret-vendor', 'secret-system', 'secret-profile'):
        assert secret not in prompt
    assert '17' in prompt  # The judge may see the synthetic key.
    assert 'Earlier question' in prompt


def test_retry_once_and_failure_is_not_a_grade(tmp_path):
    items = fixture_run(tmp_path)[0][:2]
    calls = []
    def invoke(prompt):
        calls.append(prompt)
        return SimpleNamespace(value={} if len(calls) <= 3 else VERDICT, model='fictional-grader', cost_usd=0, usage={})
    result, attempts = grade_items(items, invoke, seed=1)
    assert len(calls) == 4
    assert len(attempts) == 4
    assert [r['status'] for r in result].count('failed') == 1
    assert [r['status'] for r in result].count('graded') == 1
    assert next(r for r in result if r['status'] == 'failed')['verdict'] is None
    assert all(a['prompt_sha256'] and a['elapsed_seconds'] >= 0 for a in attempts)


def test_transport_failure_no_silent_grade(tmp_path):
    def invoke(prompt):
        raise ModelUnavailable('CLI failed')
    result, attempts = grade_items(fixture_run(tmp_path)[0][:1], invoke, seed=2)
    assert result[0]['status'] == 'failed'
    assert result[0]['attempts'] == 1
    assert result[0]['verdict'] is None


def test_join_and_failed_denominator(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    rows = [dict(item_id=items[0]['id'], status='graded', verdict=VERDICT), dict(item_id=items[-1]['id'], status='failed', verdict=None)]
    joined = join_results(rows, mapping, cases)
    assert joined['arms']['a']['graded'] == 1
    assert joined['arms']['b']['failed'] == 1
    assert joined['families']['chart']['scheduled'] == 1
    assert joined['arms']['b']['correct_percent_of_scheduled'] == 0
    with pytest.raises(ValueError, match='missing'):
        join_results(rows, {}, cases)
    with pytest.raises(ValueError, match='duplicate'):
        join_results(rows + rows, mapping, cases)


def test_kappa_hand_computed():
    # human [yes,yes,yes,no], judge [yes,yes,no,no]: Po=.75, Pe=.5, k=.5
    m = confusion_metrics(['yes','yes','yes','no'], ['yes','yes','no','no'], ['yes','no'])
    assert m['n'] == 4
    assert m['percent_agreement'] == 75
    assert m['cohens_kappa'] == .5
    assert m['confusion_matrix'] == [[2,1],[0,1]]
    assert confusion_metrics(['yes'], ['yes'], ['yes','no'])['cohens_kappa'] is None
    assert confusion_metrics([], [], ['yes','no'])['percent_agreement'] is None


def human_return(bundle_id, ids):
    return dict(schema_version='railway-judge-check-return/1', bundle_id=bundle_id, labeller='andrey', exported_at='test', grades=[dict(item_id=i, correctness='wrong', behaviour='said_not_held', support='no_citation', note=None, time_ms=1, saved_at='test') for i in ids])


def test_agreement_validates_bundle_and_tracks_exclusions(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    bundle = build_bundle(items[:3], mapping, cases, seed=4, run_id='synthetic')
    rows = [dict(item_id=i['id'], status='graded', verdict=VERDICT) for i in items[:2]]
    rows.append(dict(item_id=items[2]['id'], status='failed', verdict=None))
    human = human_return(bundle['bundle_id'], [i['id'] for i in items[:3]])
    human['grades'][1]['correctness'] = 'cannot_tell'
    metrics = agreement(dict(items=rows), human, bundle)
    assert metrics['questions']['correctness']['n'] == 1
    assert metrics['questions']['behaviour']['n'] == 2
    assert metrics['questions']['support']['percent_agreement'] == 100
    assert metrics['excluded_model_failures'] == 1
    assert metrics['questions']['correctness']['cannot_tell'] == 1
    human['bundle_id'] = 'wrong-bundle'
    with pytest.raises(ValueError, match='bundle'):
        agreement(dict(items=rows), human, bundle)


def test_agreement_rejects_duplicate_and_unknown_ids(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    b = build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic')
    rows = [dict(item_id=items[0]['id'], status='graded', verdict=VERDICT)]
    h = human_return(b['bundle_id'], [items[0]['id']] * 2)
    with pytest.raises(ValueError, match='duplicate'):
        agreement(dict(items=rows), h, b)
    h['grades'] = h['grades'][:1]
    h['grades'][0]['item_id'] = 'unknown'
    with pytest.raises(ValueError, match='unknown'):
        agreement(dict(items=rows), h, b)


def test_stratified_sampling_repeatable_without_replacement(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    selected = sample_items(items, mapping, cases, count=8, seed=11)
    assert selected == sample_items(items, mapping, cases, count=8, seed=11)
    assert len({i['id'] for i in selected}) == 8
    strata = [(mapping[i['id']]['arm'], cases[mapping[i['id']]['case_id']]['category']) for i in selected]
    assert all(strata.count(s) == 2 for s in set(strata))
    assert len(sample_items(items, mapping, cases, count=100, seed=1)) == len(items)


def test_bundle_schema_and_no_invented_sources(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    b = build_bundle(items[:1], mapping, cases, seed=3, run_id='synthetic')
    assert b['items'][0]['system_answer']['citations'] == []
    assert b['items'][0]['answer_key']['value'] == '17'
    assert b['items'][0]['item_id'] == items[0]['id']
    cases[mapping[items[0]['id']]['case_id']]['language'] = 'de'
    with pytest.raises(ValueError, match='English'):
        build_bundle(items[:1], mapping, cases, seed=3, run_id='synthetic')


def test_keys_and_return_labels_cannot_be_written_in_repo(tmp_path, monkeypatch):
    from railway_engine.evaluation.judge.contracts import REPO
    with pytest.raises(ValueError, match='repository'):
        external_path(REPO / 'output' / 'judge-blinded.json')
    with pytest.raises(ValueError, match='repository'):
        external_path(REPO / 'output' / 'judge-check-answers.json')
    items, mapping, cases = fixture_run(tmp_path)
    monkeypatch.setenv('RAIL_DATA_ROOT', str(tmp_path / 'data'))
    with pytest.raises(ValueError, match='j-judge'):
        write_bundle(build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic'), tmp_path / 'elsewhere')


@pytest.mark.parametrize('answering', ['claude-sonnet-5-5', 'sonnet', 'anthropic/claude-sonnet-4-5'])
def test_same_answering_model_refused(answering):
    with pytest.raises(ValueError, match='independent'):
        independent('sonnet', [answering])


def test_model_cli_envelope_and_flags(monkeypatch):
    calls = []
    def run(args, **kwargs):
        calls.append((args,kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps(dict(structured_output=VERDICT, modelUsage={'claude-sonnet-example': {}}, total_cost_usd=.001, usage={})), stderr='')
    monkeypatch.setattr('railway_engine.evaluation.judge.model.subprocess.run', run)
    result = ModelCLI('claude', timeout=2)('synthetic prompt')
    assert result.value == VERDICT
    assert result.model == 'claude-sonnet-example'
    assert calls[0][0][:7] == ['claude','-p','--model','sonnet','--output-format','json','--tools']
    assert calls[0][1]['input'] == 'synthetic prompt'
    args = calls[0][0]
    assert '$schema' not in json.loads(args[args.index('--json-schema') + 1])


def test_load_run_joins_frozen_categories(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    (tmp_path/'judge-blinded.json').write_text(json.dumps(dict(schema_version='railway-defense-judge-v1', items=items)))
    (tmp_path/'judge-map.json').write_text(json.dumps(mapping))
    suite = tmp_path/'checkpoint'/'snapshot'; suite.mkdir(parents=True)
    (suite/'suite.json').write_text(json.dumps(dict(cases=list(cases.values()))))
    loaded = load_run(tmp_path)
    assert loaded[2] == cases


def test_original_family_survives_coarser_execution_category(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    cases[mapping[items[0]['id']]['case_id']].update(family='calculation', category='derivation')
    result = join_results([dict(item_id=items[0]['id'], status='graded', verdict=VERDICT)], mapping, cases)
    assert 'calculation' in result['families']
    assert 'derivation' not in result['families']


def test_cli_configuration_error_does_not_use_fallback(monkeypatch):
    from railway_engine.evaluation.judge.model import SubscriptionJudge
    calls = []
    monkeypatch.setattr('railway_engine.evaluation.judge.model.shutil.which', lambda _: '/bin/fictional')
    monkeypatch.setattr(ModelCLI, 'get_version', lambda self: 'test')
    def call(self, prompt):
        calls.append(self.backend)
        raise ValueError('invalid schema configuration')
    monkeypatch.setattr(ModelCLI, '__call__', call)
    with pytest.raises(ValueError):
        SubscriptionJudge(['fictional-answerer'])('test')
    assert calls == ['claude']


def test_both_cli_unavailable_stops_after_one_item(tmp_path, monkeypatch):
    from railway_engine.evaluation.judge.model import SubscriptionJudge, BothModelsUnavailable
    monkeypatch.setattr('railway_engine.evaluation.judge.model.shutil.which', lambda _: '/bin/fictional')
    monkeypatch.setattr(ModelCLI, 'get_version', lambda self: 'test')
    calls = []
    def call(self, prompt):
        calls.append(self.backend)
        raise ModelUnavailable(self.backend + ' not available')
    monkeypatch.setattr(ModelCLI, '__call__', call)
    with pytest.raises(BothModelsUnavailable, match='Neither CLI'):
        grade_items(fixture_run(tmp_path)[0], SubscriptionJudge(['fictional-answerer']), seed=1)
    assert calls == ['claude', 'codex']


def test_cli_bundle_grade_join_agreement_without_live_model(tmp_path, monkeypatch):
    from railway_engine.evaluation.judge.cli import main
    items, mapping, cases = fixture_run(tmp_path)
    cases[mapping[items[0]['id']]['case_id']]['language'] = 'de'
    class Renderer:
        version = 'fake-renderer'
        def __init__(self, **kwargs): pass
        def __call__(self, prompt):
            texts = json.loads(prompt.split('\nINPUT_JSON:\n')[1])['texts']
            return SimpleNamespace(value={'texts': texts}, model='claude-sonnet-5-5', cost_usd=0, usage={})
    monkeypatch.setattr('railway_engine.evaluation.judge.cli.EnglishRenderer', Renderer)
    run = tmp_path / 'run'; run.mkdir()
    (run / 'judge-blinded.json').write_text(json.dumps(dict(schema_version='railway-defense-judge-v1', items=items)))
    (run / 'judge-map.json').write_text(json.dumps(mapping))
    frozen = run / 'checkpoint' / 'frozen'; frozen.mkdir(parents=True)
    (frozen / 'suite.json').write_text(json.dumps(dict(cases=list(cases.values()))))
    (run / 'qualification.json').write_text(json.dumps(dict(model_id='fictional-answerer')))
    monkeypatch.setenv('RAIL_DATA_ROOT', str(tmp_path / 'data'))
    out = tmp_path / 'data' / 'defense' / 'j-judge' / 'page'
    assert main(['bundle','--run',str(run),'--count','4','--out-dir',str(out)]) == 0
    b = json.loads((out / 'bundle.json').read_text())
    class Fake:
        model = 'fictional-grader'
        version = 'fake-1'
        unavailable = []
        def __init__(self, *a, **kw): pass
        def __call__(self, prompt):
            return SimpleNamespace(value=VERDICT, model=self.model, cost_usd=0, usage={})
    monkeypatch.setattr('railway_engine.evaluation.judge.cli.SubscriptionJudge', Fake)
    assert main(['grade','--run',str(run),'--bundle',str(out/'bundle.json'),'--seed','1']) == 0
    rows = json.loads((run / 'judge-results.json').read_text())
    assert len(rows['items']) == 4
    assert all(r['status'] == 'graded' for r in rows['items'])
    assert 'prompt_sha256' in (run/'run.txt').read_text()
    assert main(['grade','--run',str(run)]) == 1  # Never overwrite an existing result.
    h = human_return(b['bundle_id'], [i['item_id'] for i in b['items']])
    hp = tmp_path / 'synthetic-return.json'; hp.write_text(json.dumps(h))
    assert main(['agreement','--judge-results',str(run/'judge-results.json'),'--human-return',str(hp),'--bundle',str(out/'bundle.json'),'--out-dir',str(tmp_path/'agreement')]) == 0
    assert main(['join','--run',str(run),'--out-dir',str(tmp_path/'joined')]) == 0


def test_generated_key_and_labels_stay_external(tmp_path, monkeypatch):
    from railway_engine.evaluation.judge.contracts import REPO
    items, mapping, cases = fixture_run(tmp_path)
    sentinel = 'PRIVATE_' + 'SENTINEL_731945'
    items[0]['expected']['targets'][0]['value'] = sentinel
    monkeypatch.setenv('RAIL_DATA_ROOT', str(tmp_path / 'data'))
    bundle = build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic')
    target, page = write_bundle(bundle, tmp_path/'data'/'defense'/'j-judge'/'page')
    assert sentinel in target.read_text() and sentinel in page.read_text()
    for path in (REPO/'src'/'railway_engine'/'evaluation'/'judge').glob('*'):
        if path.is_file():
            assert sentinel not in path.read_text()
    assert REPO not in target.parents and REPO not in page.parents


def test_bundle_sources_are_answer_citations_not_key_sources(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    item = items[0]
    item['sources'] = {'S1': {'title_en':'A held source only'}}
    item['checked_evidence'] = {'actual-1': {'publisher':'Fictional Statistics','locator':'row 1','facts':[{'value':17}]}}
    b = build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic')
    citations = b['items'][0]['system_answer']['citations']
    assert [c['id'] for c in citations] == ['actual-1']
    assert 'A held source only' not in json.dumps(citations)


def test_explicit_identity_names_in_answer_text_are_redacted(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    items[0]['answer']['limitations'] = ['FictionalArm passage context only. Engineering text remains intact.']
    mapping[items[0]['id']]['arm'] = 'fictionalarm'
    prompt = make_prompt(items[0], identity_names=['fictionalarm', 'fictional-answerer'])
    assert 'fictionalarm' not in prompt.lower()
    assert 'Engineering text remains intact' in prompt
    b = build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic')
    assert 'fictionalarm' not in json.dumps(b).lower()
    assert '[assistant]' in b['items'][0]['system_answer']['text']


def test_codex_fallback_uses_worktree_and_disables_context_tools(monkeypatch):
    from railway_engine.evaluation.judge.contracts import REPO
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        Path(args[args.index('--output-last-message')+1]).write_text(json.dumps(VERDICT))
        return SimpleNamespace(returncode=0, stdout='{"type":"turn.completed","usage":{"input_tokens":1}}', stderr='')
    monkeypatch.setattr('railway_engine.evaluation.judge.model.subprocess.run', run)
    result = ModelCLI('codex')('synthetic prompt')
    args = calls[0]
    assert args[args.index('-C')+1] == str(REPO)
    assert 'project_doc_max_bytes=0' in args
    assert '--ignore-user-config' in args and '--ignore-rules' in args
    assert 'shell_tool' in args and 'multi_agent' in args
    assert 'web_search="disabled"' in args
    assert result.value == VERDICT


def test_privacy_guard_resolves_symlinks(tmp_path):
    from railway_engine.evaluation.judge.contracts import REPO
    link = tmp_path / 'repo-link'
    link.symlink_to(REPO, target_is_directory=True)
    with pytest.raises(ValueError, match='repository'):
        external_path(link / 'judge-check-answers.json')


def test_number_and_citation_preservation():
    from railway_engine.evaluation.judge.rendering import validate_preservation
    validate_preservation('2015: -12,104.50 MIO_PKM [S1] [S1]', 'In 2015: -12,104.50 MIO_PKM [S1] [S1]')
    for bad in ('2015: -12104.50 [S1] [S1]', '2015: -12,104.50 [S1]', '2015: -12,104.50 [S2] [S1]', '20150: -12,104.50 [S1] [S1]'):
        with pytest.raises(ValueError):
            validate_preservation('2015: -12,104.50 [S1] [S1]', bad)


def test_sampling_covers_every_family_before_repeating(tmp_path):
    items, mapping, cases = fixture_run(tmp_path)
    for n, case in enumerate(cases.values()):
        case['family'] = f'family-{n}'
    for seed in range(30):
        selected = sample_items(items, mapping, cases, count=len(cases), seed=seed)
        assert len({cases[mapping[i['id']]['case_id']]['family'] for i in selected}) == len(cases)


def test_rendering_retry_exclusion_and_original_binding(tmp_path):
    from railway_engine.evaluation.judge.rendering import render_items
    items, mapping, cases = fixture_run(tmp_path)
    cases[mapping[items[0]['id']]['case_id']]['language'] = 'de'
    calls = []
    def invoke(prompt):
        payload = json.loads(prompt.split('\nINPUT_JSON:\n')[1])
        calls.append(payload)
        texts = payload['texts'].copy()
        if len(calls) == 1:
            texts['answer_key.text'] = 'A number omitted.'
        return SimpleNamespace(value={'texts': texts}, model='claude-sonnet-5-5', cost_usd=0, usage={})
    records, excluded = render_items(items[:1], mapping, cases, invoke)
    assert not excluded and len(calls) == 2
    b = build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic', renderings=records)
    assert b['items'][0]['translated'] is True
    assert b['items'][0]['translation']['original']['question_en'] == items[0]['question']
    items[0]['question'] = 'Changed original'
    with pytest.raises(ValueError, match='original'):
        build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic', renderings=records)
    def invalid(prompt):
        return SimpleNamespace(value={'texts': {}}, model='claude-sonnet-5-5', cost_usd=0, usage={})
    records, excluded = render_items(items[:1], mapping, cases, invalid)
    assert not records and len(excluded) == 1
    assert len(excluded[0]['attempts']) == 2 and excluded[0]['reason']


def test_translated_page_and_agreement_split(tmp_path, monkeypatch):
    from railway_engine.evaluation.judge.rendering import render_items
    from railway_engine.evaluation.judge.agreement import agreement_markdown
    items, mapping, cases = fixture_run(tmp_path)
    cases[mapping[items[0]['id']]['case_id']]['language'] = 'de'
    def invoke(prompt):
        texts = json.loads(prompt.split('\nINPUT_JSON:\n')[1])['texts']
        return SimpleNamespace(value={'texts': texts}, model='claude-sonnet-5-5', cost_usd=0, usage={})
    records, excluded = render_items(items[:2], mapping, cases, invoke)
    b = build_bundle(items[:2], mapping, cases, seed=1, run_id='synthetic', renderings=records)
    monkeypatch.setenv('RAIL_DATA_ROOT', str(tmp_path/'data'))
    target, page = write_bundle(b, tmp_path/'data'/'defense'/'j-judge'/'translated')
    assert 'translated' in page.read_text() and 'Show original text' in page.read_text()
    h = human_return(b['bundle_id'], [i['id'] for i in items[:2]])
    rows = [dict(item_id=i['id'], status='graded', verdict=VERDICT) for i in items[:2]]
    rows[1]['verdict'] = dict(VERDICT, correctness='correct')
    report = agreement(dict(items=rows), h, b)
    assert report['questions']['correctness']['percent_agreement'] == 50
    assert report['by_translation']['translated']['questions']['correctness']['percent_agreement'] == 100
    assert report['by_translation']['native']['questions']['correctness']['percent_agreement'] == 0
    assert 'Translated items' in agreement_markdown(report)


def test_renderer_channel_schema_model_and_subscription(monkeypatch):
    from railway_engine.evaluation.judge.rendering import EnglishRenderer
    monkeypatch.setattr(ModelCLI, 'get_version', lambda self: 'test')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'fictional-key')
    monkeypatch.setenv('CLAUDE_CODE_USE_BEDROCK', '1')
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout=json.dumps(dict(structured_output={'texts': {'question_en': 'Question 2015 [S1]'}}, modelUsage={'claude-sonnet-5-5': {}}, usage={})), stderr='')
    monkeypatch.setattr('railway_engine.evaluation.judge.model.subprocess.run', run)
    result = EnglishRenderer()('Render\nINPUT_JSON:\n' + json.dumps({'texts': {'question_en': 'Frage 2015 [S1]'}}))
    args, kwargs = calls[0]
    assert args[args.index('--model')+1] == 'claude-sonnet-5-5'
    assert args[args.index('--tools')+1] == ''
    assert 'ANTHROPIC_API_KEY' not in kwargs['env'] and 'CLAUDE_CODE_USE_BEDROCK' not in kwargs['env']
    assert result.model == 'claude-sonnet-5-5'
    schema = json.loads(args[args.index('--json-schema')+1])
    assert schema['properties']['texts']['required'] == ['question_en']


def test_renderer_channel_failure_stops_without_fallback(tmp_path):
    from railway_engine.evaluation.judge.rendering import render_items
    items, mapping, cases = fixture_run(tmp_path)
    for case in cases.values():
        case['language'] = 'de'
    calls = []
    def unavailable(prompt):
        calls.append(prompt)
        raise ModelUnavailable('subscription unavailable')
    with pytest.raises(ModelUnavailable):
        render_items(items, mapping, cases, unavailable)
    assert len(calls) == 1


def test_preservation_applies_per_field_and_protected_literals():
    from railway_engine.evaluation.judge.rendering import validate_texts
    source = {'question_en': '2015 [S1] Example Rail', 'answer_key.text': '17 MIO_PKM'}
    for rendered in ({'question_en': '17 [S1] Example Rail', 'answer_key.text': '2015 MIO_PKM'},
                     {'question_en': '2015 [S1] Changed Rail', 'answer_key.text': '17 MIO_PKM'},
                     {'question_en': '2015 [S1] Example Rail', 'answer_key.text': '17 million passenger-km'}):
        with pytest.raises(ValueError):
            validate_texts(source, rendered, ['MIO_PKM', 'Example Rail'])


def test_rendered_text_is_distinct_from_original_and_tampering_rejected(tmp_path):
    from railway_engine.evaluation.judge.rendering import render_items
    from railway_engine.evaluation.judge.contracts import validate_a5, a5_projection
    items, mapping, cases = fixture_run(tmp_path)
    item = items[0]
    cases[mapping[item['id']]['case_id']]['language'] = 'de'
    item['question'] = 'Wie viele 2015?'
    item['expected'] = dict(kind='behaviour', text='Die Bahn: 17 [S1]')
    item['answer']['coverage'][0]['detail'] = 'Keine Angabe 2015 [S1]'
    def invoke(prompt):
        texts = json.loads(prompt.split('\nINPUT_JSON:\n')[1])['texts']
        texts.update(question_en='How many in 2015?', **{'answer_key.text': 'Railway: 17 [S1]', 'system_answer.text': 'No value for 2015 [S1]'})
        return SimpleNamespace(value={'texts': texts}, model='claude-sonnet-5-5', cost_usd=0, usage={})
    records, excluded = render_items(items[:1], mapping, cases, invoke)
    b = build_bundle(items[:1], mapping, cases, seed=1, run_id='synthetic', renderings=records)
    view = b['items'][0]
    assert view['question_en'] == 'How many in 2015?'
    assert view['translation']['original']['system_answer.text'] == 'Keine Angabe 2015 [S1]'
    assert view['system_answer']['text'] == 'No value for 2015 [S1]'
    assert item['question'] == 'Wie viele 2015?'
    for patch in ({'translated': False}, {'question_en': 'How many in 2016?'}):
        changed = copy.deepcopy(b)
        changed['items'][0].update(patch)
        with pytest.raises(ValueError):
            validate_a5(changed, 'bundle')
    legacy = a5_projection(b)
    validate_a5(legacy, 'bundle')
    human = human_return(legacy['bundle_id'], [item['id']])
    report = agreement(dict(items=[]), human, legacy)
    assert report['by_translation']['translated']['missing_model_items'] == 1
    assert report['by_translation']['native']['bundle_count'] == 0
