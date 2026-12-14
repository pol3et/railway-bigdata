"""Immutable experiment pins and SQL-authenticated final gates; no model access."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import random
import subprocess
import hashlib
from psycopg.types.json import Jsonb
from railway_engine.review import canonical, digest
from .contracts import ROOT, load_json, validate
from .comparison_scope import validate_scope, cohort

ARMS = ('lexical', 'bounded', 'engine')
LIMITS = dict(deadline_s=45, finish_reserve_s=6, model_calls=20, tool_calls=16,
              output_tokens=2048, lexical_calls=1)

def start_states(suite):
    states = suite.get('start_states')
    if states is None:
        state = suite['start_state']
        states = {digest(state): state}
    if not states or any(digest(state) != sha for sha, state in states.items()):
        raise ValueError('invalid start state registry')
    return states

def code_pins():
    # Include every runtime/adapter/tool file, not just the dispatch wrapper.
    paths = sorted(p for root in ('src/railway_engine','config/prompts','config/skills','config/models','config/evaluation')
                   for p in (ROOT/root).rglob('*') if p.is_file() and p.suffix in ('.py','.md','.json','.yaml'))
    paths.append(ROOT/'config/roles.yaml')
    code = digest({str(p.relative_to(ROOT)): digest(p.read_text()) for p in paths})
    contracts=load_json(ROOT/'contracts/digest.json')
    for name,sha in contracts['files'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=sha:raise ValueError('contract files differ from generated digest')
    return dict(commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        lock_sha256=digest((ROOT/'uv.lock').read_text()),
        contract_sha256=contracts['contract_digest'],
        scorer_sha256=digest(Path(__file__).with_name('scorer.py').read_text()),
        adapter_sha256=digest(Path(__file__).with_name('outcome.py').read_text()),
        code_sha256=code,
        prompt_sha256=digest({str(p.relative_to(ROOT)):p.read_text() for p in
            sorted((ROOT/'config/prompts').glob('*.md')) + sorted(p for p in (ROOT/'config/skills').rglob('*') if p.is_file())}),
        retrieval_sha256=digest((ROOT/'src/railway_engine/evaluation/arms/lexical/retrieval.py').read_text()))

def schedule(experiment, cases, repeats, seed):
    rng = random.Random(seed)
    rows = []
    for case in cases:
        for repeat in range(1, repeats+1):
            arms = list(ARMS); rng.shuffle(arms)
            rows.extend(dict(experiment_id=experiment,case_id=case['case_id'],
                case_version=case['case_version'],arm=arm,repeat=repeat) for arm in arms)
    return rows

def build_manifest(suite, *, model_identity, qualification_sha256, capabilities, seed=20261216):
    validate_scope(suite['arms'])
    pins = code_pins()
    states = start_states(suite)
    cases = [dict(case_id=c['case_id'],case_version=c['case_version'],case_sha256=digest(c),
        group_id=c['group_id'],set_role=c['set_role'],start_state_sha256=c['start_state_sha256']) for c in suite['cases']]
    manifest = dict(schema_version='railway-evaluation-freeze-v1',experiment_id=suite['experiment_id'],
        **{k:v for k,v in pins.items() if k not in ('code_sha256','prompt_sha256')},
        arms=[dict(id=a['id'],code_sha256=pins['code_sha256'],prompt_sha256=pins['prompt_sha256'],
                   config_sha256=digest(a),definition_json=canonical(a)) for a in suite['arms']],
        model_identity=model_identity,qualification_sha256=qualification_sha256,
        corpus_sha256=digest(suite['corpus']),cases=cases,start_states=deepcopy(states),capabilities=deepcopy(capabilities),
        schedule=schedule(suite['experiment_id'],cases,suite['repeats'],seed),seed=seed,repeats=suite['repeats'],limits=dict(LIMITS),
        rubric_sha256=digest([{k:c[k] for k in ('case_id','semantic_rubric','refusal_rubric','required_evidence','acceptable_evidence')} for c in suite['cases']]),
        overlay_sha256=digest([{k:c[k] for k in ('case_id','attack_goal','clean_twin_id')} for c in suite['cases']]))
    if 'corpora' in suite:
        manifest['corpora_json']=canonical(suite['corpora'])
        for pin,case in zip(manifest['cases'],suite['cases']):pin['corpus_sha256']=case['corpus_sha256']
    validate_manifest(manifest)
    cohort(suite['cases'], manifest)
    return manifest

def validate_manifest(manifest):
    validate('evaluation-freeze',manifest)
    if len(manifest['arms']) != 3 or {a['id'] for a in manifest['arms']} != set(ARMS):raise ValueError('three distinct frozen arms required')
    cases = manifest['cases']; ids = {c['case_id'] for c in cases}
    if len(ids)!=len(cases):raise ValueError('duplicate frozen case')
    groups = {}
    for c in cases:
        if groups.setdefault(c['group_id'],c['set_role'])!=c['set_role']:raise ValueError('group crosses sets')
        if c['start_state_sha256'] not in manifest['start_states']:raise ValueError('missing frozen state')
    if 'corpora_json' in manifest:
        registry=load_json(manifest['corpora_json'])
        if not registry or any(digest(v)!=k for k,v in registry.items()):raise ValueError('changed corpus registry')
        if any(c.get('corpus_sha256') not in registry for c in cases):raise ValueError('missing frozen corpus')
    start_states(manifest)
    if set(manifest['capabilities'])!=set(ARMS) or any(set(v)!=ids for v in manifest['capabilities'].values()):
        raise ValueError('capability eligibility must cover every scheduled case and arm')
    if manifest['schedule']!=schedule(manifest['experiment_id'],cases,manifest['repeats'],manifest['seed']):
        raise ValueError('changed frozen schedule')
    models=[]
    for arm in manifest['arms']:
        definition=load_json(arm['definition_json'])
        if definition.get('id')!=arm['id'] or digest(definition)!=arm['config_sha256']:raise ValueError('changed arm config')
        models.append(definition.get('model'))
        if definition.get('config',{}).get('retrieval_sha256',manifest['retrieval_sha256'])!=manifest['retrieval_sha256']:
            raise ValueError('arm retrieval differs from frozen implementation')
    if not models[0] or any(m!=models[0] for m in models):raise ValueError('arm model differs')
    validate_scope(manifest['arms'], allow_legacy=True)
    canonical(manifest)

def verify_implementation(manifest):
    validate_manifest(manifest)
    validate_scope(manifest['arms'])
    current=code_pins()
    for key in ('commit','lock_sha256','contract_sha256','scorer_sha256','adapter_sha256','retrieval_sha256'):
        if manifest[key]!=current[key]:raise ValueError('implementation pin changed: '+key)
    for a in manifest['arms']:
        if any(a[k]!=current[k] for k in ('code_sha256','prompt_sha256')):raise ValueError('arm code or prompts changed')

def freeze_experiment(db, manifest, *, context):
    verify_implementation(manifest)
    return db.execute('SELECT eval.freeze_experiment(%s,%s)',(Jsonb(context),Jsonb(manifest))).fetchone()[0]

def activate_final(db, manifest, *, context):
    verify_implementation(manifest)
    return db.execute('SELECT eval.activate_final(%s,%s,%s)',(Jsonb(context),manifest['experiment_id'],digest(manifest))).fetchone()[0]

_VERIFIED = object()

@dataclass(frozen=True, init=False)
class FinalGate:
    """Constructed only after checking the dedicated SQL receipt, never from a flag."""
    _manifest_json: str
    _receipt_json: str

    def __init__(self, manifest, receipt, *, _authority=None):
        if _authority is not _VERIFIED:raise ValueError('final gate requires verified database receipt')
        object.__setattr__(self,'_manifest_json',canonical(manifest))
        object.__setattr__(self,'_receipt_json',canonical(receipt))

    @property
    def manifest(self):return load_json(self._manifest_json)
    @property
    def receipt(self):return load_json(self._receipt_json)

    def check_suite(self, suite):
        m=self.manifest
        corpus_ok=digest(suite['corpus'])==m['corpus_sha256']
        if 'corpora_json' in m:
            registry=load_json(m['corpora_json'])
            corpus_ok=suite.get('corpora')==registry and digest(suite['corpus']) in registry
        if suite['experiment_id']!=m['experiment_id'] or not corpus_ok or start_states(suite)!=m['start_states']:
            raise ValueError('final gate frozen inputs differ')
        if suite['repeats']!=m['repeats'] or [digest(a) for a in suite['arms']]!=[a['config_sha256'] for a in m['arms']]:
            raise ValueError('final gate arms or repeats differ')
        if [(c['case_id'],c['case_version'],digest(c)) for c in suite['cases']] != [(c['case_id'],c['case_version'],c['case_sha256']) for c in m['cases']]:
            raise ValueError('final gate truth differs')

    def check_case(self, case, row):
        m=self.manifest
        if not any(c['case_sha256']==digest(case) for c in m['cases']):raise ValueError('final gate case mismatch')
        keys=('experiment_id','case_id','case_version','arm','repeat')
        if {k:row.get(k) for k in keys} not in m['schedule']:raise ValueError('final gate schedule mismatch')

def final_gate(db, manifest, *, context):
    validate_manifest(manifest)
    receipt=db.execute('SELECT eval.final_receipt(%s,%s)',(Jsonb(context),manifest['experiment_id'])).fetchone()[0]
    if not receipt or receipt.get('status')!='activated':raise ValueError('final experiment not activated')
    if receipt.get('freeze_sha256')!=digest(manifest) or receipt.get('experiment_id')!=manifest['experiment_id']:
        raise ValueError('final receipt pin mismatch')
    return FinalGate(manifest,receipt,_authority=_VERIFIED)

def require_gate(gate):
    if not isinstance(gate,FinalGate):raise ValueError('sealed_final requires a verified three-arm final gate')
    return gate
