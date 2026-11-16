"""D1-D5 command surfaces reject missing prerequisites before runtime work."""
import json
from railway_engine.evaluation.checkpoint.cli import main

def test_freeze_rejects_empty_manifest(tmp_path):
    path=tmp_path/'freeze.json';path.write_text('{}')
    assert main(['freeze','--manifest',str(path),'--out',str(tmp_path/'out')])==2

def test_activation_rejects_changed_manifest(tmp_path):
    path=tmp_path/'freeze.json';path.write_text('{}')
    assert main(['activate-final','--freeze',str(path)])==2

def test_compare_requires_explicit_live_course(tmp_path,manifest):
    path=tmp_path/'freeze.json';path.write_text(json.dumps(manifest))
    assert main(['compare','--freeze',str(path),'--out',str(tmp_path/'out')])==78

def test_compare_no_hosted_substitution(tmp_path,manifest):
    path=tmp_path/'freeze.json';path.write_text(json.dumps(manifest))
    assert main(['compare','--freeze',str(path),'--out',str(tmp_path/'out'),'--live','--model-profile','hosted'])==78
