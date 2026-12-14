from copy import deepcopy
from railway_engine.review import digest
from railway_engine.evaluation.checkpoint.comparison_scope import declare_scope
from railway_engine.evaluation.checkpoint.freeze import build_manifest, validate_manifest
from railway_engine.evaluation.checkpoint.runner import validate_suite

def test_per_case_corpus_pins_do_not_rewrite_original_truth(suite):
 s=declare_scope(deepcopy(suite)); original=deepcopy(s['cases'][0]); extra=deepcopy(s['corpus']);extra['source_asof']='2026-11-02T00:00:00Z'
 s['corpora']={digest(s['corpus']):s['corpus'],digest(extra):extra}
 second=deepcopy(s['cases'][0]);second['case_id']+='-other';second['corpus_sha256']=digest(extra);s['cases'].append(second)
 validate_suite(s)
 caps={a['id']:{c['case_id']:True for c in s['cases']} for a in s['arms']}
 m=build_manifest(s,model_identity={'profile':'hosted','model_id':'qualified'},qualification_sha256='a'*64,capabilities=caps)
 validate_manifest(m)
 assert s['cases'][0]==original
 assert m['cases'][1]['corpus_sha256']==digest(extra)
