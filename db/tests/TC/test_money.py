from .test_manifests import context, body, register, rows


def test_contribution_kind_preserves_source_meaning(f,db):
    e,ev,_=f.edition()
    rd=f.reading(e)
    f.publish(rd, records=[dict(kind='money_flow',lineage_key='project:grant',evidence_id=str(ev),data=dict(
        context_label='Synthetic grant',kind='contribution_reported',amount='57176627',amount_raw='57,176,627',
        currency='EUR',currency_source='source column',price_basis='unknown',vat_basis='unknown',
        determination='reported',balance_role='unknown',qualifiers={'grain':'project','scope':'EU contribution'}))])
    rid=str(f.scalar("SELECT id FROM core.record WHERE kind='money_flow'"))
    c=context(db); sha=register(db,c,body(db,c))
    data=rows(db,c,sha,'records',[rid])[0]['data']
    assert data['label']=='EU contribution as reported; finality unknown'
    assert data['amount']=='57176627'
    assert data['amount_raw']=='57,176,627'
    assert data['qualifiers']['grain']=='project'
