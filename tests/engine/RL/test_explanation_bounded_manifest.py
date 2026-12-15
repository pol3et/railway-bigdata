from copy import deepcopy
from types import SimpleNamespace
from railway_engine.tools.evidence.explanation_snapshot import merge_explanation_documents

def test_explanation_reserves_numeric_evidence_and_discloses_bounded_documents():
    def candidate(ident, count):
        return dict(document_id=ident,title=ident,named=False,score=1,identity_bound=count,metadata_bound=1000)
    ranked=[candidate('report-a',19000),candidate('large-report',60000),candidate('report-b',9000)]
    class Db:
        def __init__(self): self.selected=None
        def execute(self,sql,args):
            if 'document_candidates(' in sql:
                return SimpleNamespace(fetchone=lambda:(ranked,))
            assert 'document_snapshot_candidates(' in sql
            self.selected=args[2]
            return SimpleNamespace(fetchone=lambda:({'representations':{'documents':self.selected}},))
    db=Db()
    subject=SimpleNamespace(geo='CZ',metric_id='rail.passengers',period_from='2019',period_to='2020')
    manifest={'catalogue':{'metric':['unchanged']},'readings':['numeric-source'],'representations':{},'selected_results':['historic-result']}
    before=deepcopy(manifest)
    extra={'manifest':manifest,'snapshot_data':'checked statistic payload'}
    merge_explanation_documents(db,{'source_asof':'source-clock','system_asof':'system-clock'},subject,manifest,extra)
    assert db.selected==['report-a','report-b']
    assert manifest['catalogue']==before['catalogue'] and manifest['readings']==before['readings']
    assert manifest['selected_results']==before['selected_results']
    assert extra['snapshot_data']=='checked statistic payload'
    receipt=extra['document_selection']
    assert receipt['searched_documents']==2 and receipt['total_documents']==3
    assert receipt['search_scope']==db.selected
