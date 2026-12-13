"""Manifest bounds and hashes retain their recursive JSON semantics."""
from pathlib import Path
import pytest
from psycopg.types.json import Jsonb


@pytest.mark.parametrize('value', [None,1,'text',True,[],{},
    [3,1,2,1],[[1],[2,1],{'x':[1,None,{}]}],{'x':[{'b':[2,1],'a':'é'},{'a':None}], 'y':[[[]],{'z':[True,False]}]},
    {'captures':[{'record_id':'x','reading_id':'y'}]*20,'representations':{'pages':[{'page_no':2,'reading_id':'a'},{'page_no':1,'reading_id':'b'}]}}])
def test_shape_helpers_agree_with_original_recursive_definitions(db, value):
    root=Path(__file__).resolve().parents[3]
    original=(root/'db/migrations/0026d_evidence_manifest.sql').read_text()
    start=original.index('CREATE FUNCTION serve._canonical_manifest(')
    stop=original.index('-- These private collectors',start)
    reference=original[start:stop].replace('serve._canonical_manifest','serve._canonical_manifest_reference').replace('serve._manifest_entries','serve._manifest_entries_reference')
    db.execute(reference,prepare=False)
    actual=db.execute('SELECT serve._canonical_manifest(%s),serve._manifest_entries(%s)',(Jsonb(value),Jsonb(value))).fetchone()
    expected=db.execute('SELECT serve._canonical_manifest_reference(%s),serve._manifest_entries_reference(%s)',(Jsonb(value),Jsonb(value))).fetchone()
    assert actual==expected
    assert db.execute("SELECT serve._canonical_manifest(NULL),serve._manifest_entries(NULL)").fetchone()==(None,0)
