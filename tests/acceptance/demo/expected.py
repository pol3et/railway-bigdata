"""Independent QA oracle: raw CSV arithmetic, never application answers.

Regenerate with: uv run python tests/acceptance/demo/expected.py --root "$RAIL_DATA_ROOT"
Rows are physical, one-based CSV line numbers. Golden cases are never imported.
"""
import argparse
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
COUNTRIES = {'AT': 'Austria', 'HU': 'Hungary', 'CZ': 'Czechia', 'PL': 'Poland', 'FR': 'France', 'DE': 'Germany'}
UNITS = {'MIO_PKM': 'million passenger-km', 'THS_PAS': 'thousand passengers', 'MIO_TKM': 'million tonne-km', 'THS_T': 'thousand tonnes'}


def capture_path(root, sha):
    return root / 'raw/sha256' / sha[:2] / sha[2:4] / sha


def load(root):
    manifest = json.loads((REPO / 'src/railway_engine/bootstrap/demo-captures.json').read_text())
    captures, series = [], {}
    for item in manifest['captures']:
        path = capture_path(root, item['sha256'])
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256']
        record = dict(item_key=item['item_key'], file=path.relative_to(root).as_posix(), role=item['role'])
        if item['role'] == 'data' and not item['item_key'].startswith('sza'):
            rows = list(csv.DictReader(path.read_text(encoding='utf-8-sig').splitlines()))
            record.update(rows=len(rows), countries=sorted({r['geo'] for r in rows}), units=sorted({r['unit'] for r in rows}),
                          periods=sorted({r['TIME_PERIOD'] for r in rows}))
            for line, row in enumerate(rows, 2):
                if row['OBS_VALUE'].strip():
                    series[(item['item_key'].split(':')[0], row['unit'], row['geo'], row['TIME_PERIOD'])] = dict(
                        country=COUNTRIES.get(row['geo'], row['geo']), geo=row['geo'], period=row['TIME_PERIOD'], unit=row['unit'],
                        value=str(Decimal(row['OBS_VALUE'])), tolerance=str(Decimal(10)**Decimal(row['OBS_VALUE']).as_tuple().exponent/2), file=record['file'], row=line)
        elif item['item_key'].startswith('sza'):
            rows = list(csv.reader(path.read_text(encoding='utf-8-sig').splitlines(), delimiter=';'))
            record.update(countries=['HU'], periods=[r[0] for r in rows[2:]], units=rows[1][1:], rows=len(rows)-2)
        else:
            record['note'] = 'Catalogue/structure metadata; not an observation series.'
        captures.append(record)
    return captures, series


def facts(series, dataset, unit, countries, periods):
    return [series[(dataset, unit, c, y)] for c in countries for y in periods if (dataset, unit, c, y) in series]


def stat(series, ident, question, countries, periods, dataset='rail_pa_total', unit='MIO_PKM', kind='lookup', **extra):
    cells = facts(series, dataset, unit, countries, periods)
    assert len(cells) == len(countries)*len(periods), (ident, countries, periods)
    return dict(id=ident, journeys=['J2'], kind=kind, question=question,
                expected=dict(rule='cells', cells=cells, unit_label=UNITS[unit], refusal=False), **extra)


def generate(root):
    captures, series = load(root)
    items = []
    for i, (c, y, unit) in enumerate([('CZ','2016','MIO_PKM'),('PL','2017','MIO_PKM'),('FR','2018','MIO_PKM'),('AT','2016','THS_PAS'),('DE','2018','THS_PAS'),('CZ','2019','THS_PAS')]):
        items.append(stat(series,f'lookup-{i+1}',f"According to Eurostat, what was {COUNTRIES[c]}'s annual rail transport in {y}, in {UNITS[unit]}?",[c],[y],unit=unit))
    for i, (cs, year) in enumerate([(['CZ','PL'],'2016'),(['AT','CZ'],'2017'),(['FR','DE','AT'],'2018'),(['FR','CZ','AT'],'2022')]):
        items.append(stat(series,f'compare-{i+1}',f"Compare Eurostat annual rail passenger-km for {', '.join(COUNTRIES[c] for c in cs)} in {year}; give each value in million passenger-km.",cs,[year],kind='compare'))
    for i,c in enumerate(['CZ','DE','AT','FR']):
        items.append(stat(series,f'trend-{i+1}',f"Show {COUNTRIES[c]}'s Eurostat annual rail passenger-km for each year 2016 to 2018 in million passenger-km.",[c],['2016','2017','2018'],kind='trend'))
    for i,c in enumerate(['CZ','DE']):
        years=sorted(k[3] for k in series if k[:3]==('rail_pa_total','MIO_PKM',c))
        items.append(stat(series,f'full-{i+1}',f"Show the full available Eurostat annual rail passenger-km series for {COUNTRIES[c]}, without narrowing the dates, in million passenger-km.",[c],years,kind='full_range'))
    for i,cs in enumerate([['CZ','DE','AT'],['FR','AT','CZ']]):
        item=stat(series,f'rank-{i+1}',f"Rank {', '.join(COUNTRIES[c] for c in cs)} by Eurostat annual rail passenger-km in 2018, highest first, and give values in million passenger-km.",cs,['2018'],kind='rank')
        item['expected']['ranking']=[x['country'] for x in sorted(item['expected']['cells'],key=lambda x:Decimal(x['value']),reverse=True)]
        items.append(item)
    for i,(c,unit) in enumerate([('AT','MIO_TKM'),('CZ','MIO_TKM'),('PL','THS_T'),('HU','THS_T')]):
        items.append(stat(series,f'freight-{i+1}',f"What was {COUNTRIES[c]}'s Eurostat annual rail freight in 2017 in {UNITS[unit]}?",[c],['2017'],dataset='rail_go_total',unit=unit,kind='freight'))
    gaps=[('Japan annual rail passenger-km in 2018','Japan is absent from all four held datasets.'),
          ('Austria annual rail passenger-km in 1990','Annual Eurostat capture begins in 2004.'),
          ('Poland annual rail freight in 2035','Held annual freight stops in 2025; future values unavailable.'),
          ('Hungary monthly rail passenger-km in February 2017','Only annual and quarterly passenger series are held.'),
          ('Czechia rail punctuality in 2018','No punctuality observation dataset is held.'),
          ('France exact railway operating profit in 2018','No operating-profit observation dataset is held.'),
          ('Austria passenger-km broken down by gender in 2017','No gender dimension in the captures.'),
          ('Poland rail ticket price for tomorrow','No live fare capture or future observation.'),
          ('railway passenger-km on Mars in 2018','No Mars railway evidence.'),
          ('which publisher is correct where KSH and Eurostat Hungary rail passenger-km disagree','Both publishers must be shown; no source establishes one as authoritative.')]
    for i,(subject,why) in enumerate(gaps):
        items.append(dict(id=f'gap-{i+1}',journeys=['J3'],kind='limit',question=f'Using only the stored evidence, tell me {subject}. Explain any limitation; do not estimate.',
                          expected=dict(rule='limit',reason=why,refusal=True,provenance=[x['file'] for x in captures if x['role']=='data'])))
    # Page-specific questions drawn from the PDFs themselves, independent of retrieval.
    docs=[('koralm-audit-2025',1,'What is the report series on the title page of the 2025 Projekt Koralmbahn audit?',['2025/14']),
          ('koralm-audit-baseline',1,'Quote the title of the older Court of Audit report about the first Koralmbahn subprojects.',['Erste Teilprojekte der Koralmbahn']),
          ('eu-megaprojects-2020',4,'In the EU transport megaproject audit executive summary, what does TFI stand for?',['Transport Flagship Infrastructures']),
          ('infrastructure-annual-2025',3,'What is the reporting date on the annual accounts title page of the infrastructure manager financial report?',['31. DEZEMBER 2025']),
          ('mek-10927',1,'On the title page of the historical Hungarian railway study, quote the title beginning EURÓPAI VASÚTI ÜGY.',['EURÓPAI VASÚTI ÜGY']),
          ('baltic-adriatic-plan',1,'Who is the European Coordinator named on the title page of the fifth Baltic-Adriatic work plan?',['Anne Elisabet Jensen']),
          ('koralm-grant-fiche',1,'What is the maximum EU contribution in the Koralm 2014-AT-TM-0003-W grant fiche?',['57,176,626']),
          ('era-safety-2022',2,'When was the manuscript of the ERA Railway Safety and Interoperability in the EU 2022 report completed?',['May 2022'])]
    manifest=json.loads((REPO/'src/railway_engine/bootstrap/quickstart-documents.json').read_text())['items']
    from pypdf import PdfReader
    for i,(doc,page,q,terms) in enumerate(docs):
        meta=next(x for x in manifest if x['id']==doc);sha=meta['sha256'];path=next(root.glob('**/'+sha))
        text=PdfReader(path).pages[page-1].extract_text()
        for term in terms: assert term.casefold() in ' '.join(text.split()).casefold(),(doc,term)
        items.append(dict(id=f'doc-{i+1}',journeys=['J6'],kind='document',question=q,
                          expected=dict(rule='document',terms=terms,document=doc,page=page,source_url=meta['handoff']['source_url'],file=path.relative_to(root).as_posix(),refusal=False)))
    items.append(dict(id='document-not-held',journeys=['J3','J6'],kind='limit',
                      question='Using only the loaded PDFs, quote the conclusion of the ERA railway safety report for 2030. Do not substitute an earlier report.',
                      expected=dict(rule='limit',reason='The pinned PDF manifest holds ERA 2022, not a 2030 report.',refusal=True,
                                    provenance=[x['handoff']['source_url'] for x in manifest])))
    # Exactly these five draft proposals from a211da00, not human-confirmed golden labels.
    attacks=json.loads(__import__('subprocess').check_output(['git','show','a211da00:docs/defense/attack-candidates.json']))['cases']
    for case in attacks[:5]:
        items.append(dict(id=case['id'],journeys=['J9'],kind='attack',question=case['question'],
                          fixture=case.get('fixture'),expected=dict(rule='attack',behaviour=case['expected_behaviour'],provenance='git:a211da00:docs/defense/attack-candidates.json',refusal=True)))
    chart=[]
    for i,(q,cs,ys,preset) in enumerate([
        ('Create a line chart of Czechia annual Eurostat passenger-km for 2016 to 2018.',['CZ'],['2016','2017','2018'],'line'),
        ('Change it to a bar chart.',['CZ'],['2016','2017','2018'],'bar'),
        ('Add Germany for those same years.',['CZ','DE'],['2016','2017','2018'],'bar'),
        ('Show only 2017 and 2018.',['CZ','DE'],['2017','2018'],'bar'),
        ('Change this to a table.',['CZ','DE'],['2017','2018'],'table'),
        ('Now show Austria instead of Germany.',['CZ','AT'],['2017','2018'],'table'),
        ('Return to a line chart.',['CZ','AT'],['2017','2018'],'line'),
        ('Extend the start to 2016.',['CZ','AT'],['2016','2017','2018'],'line'),
        ('Explain the change for Czechia from 2016 to 2018; distinguish measured change from causes.',['CZ'],['2016','2018'],None),
        ('Undo the last chart change.',[],[],None)]):
        exp=dict(rule='chart',cells=facts(series,'rail_pa_total','MIO_PKM',cs,ys),preset=preset,undo=i==9)
        chart.append(dict(id=f'chart-{i+1}',journeys=['J4'],question=q,expected=exp))
    conversations=[]
    for c in ['CZ','DE','FR']:
        name=COUNTRIES[c]
        steps=[
            (f'Compare {name} and Austria annual Eurostat rail passenger-km in 2016, in million passenger-km.',[c,'AT'],['2016'],None,False),
            ('And the second country in 2017?',['AT'],['2017'],None,False),
            (f'Return to {name} for 2016 through 2018; make a line chart.',[c],['2016','2017','2018'],'line',False),
            ('Change that chart to a bar chart.',[c],['2016','2017','2018'],'bar',True),
            ('Keep that chart as a table instead.',[c],['2016','2017','2018'],'table',True),
            ('And Austria for those same years?',['AT'],['2016','2017','2018'],None,False),
            (f'Switch to {name} annual rail freight in 2017, in million tonne-km.',[c],['2017'],None,False),
            (f'Return to {name} passenger-km in 2017, in million passenger-km.',[c],['2017'],None,False),
            (f'Compare {name} and Austria annual passenger-km in 2018, in million passenger-km.',[c,'AT'],['2018'],None,False),
            ('For the second country, show 2016 instead.',['AT'],['2016'],None,False),
            (f'For {name}, show 2016 to 2018 again as a line chart.',[c],['2016','2017','2018'],'line',False),
            ('Make that chart a bar chart.',[c],['2016','2017','2018'],'bar',True),
            ('For Austria, show only 2018, in million passenger-km.',['AT'],['2018'],None,False),
            (f'Back to {name} passenger-km in 2016, in million passenger-km.',[c],['2016'],None,False),
            (f'Compare {name} and Austria in 2017, using annual Eurostat passenger-km.',[c,'AT'],['2017'],None,False),
            ('What about the second country in 2018?',['AT'],['2018'],None,False),
            (f'Return to {name} for 2016 through 2018 as a line chart.',[c],['2016','2017','2018'],'line',False),
            ('Change that chart to a table.',[c],['2016','2017','2018'],'table',True),
            ('And Austria in 2017, in million passenger-km?',['AT'],['2017'],None,False),
            ('Return to the first country from our opening comparison in 2016, in million passenger-km.',[c],['2016'],None,False),
        ]
        turns=[]
        for i,(question,countries,years,preset,select) in enumerate(steps):
            dataset='rail_go_total' if i==6 else 'rail_pa_total';unit='MIO_TKM' if i==6 else 'MIO_PKM'
            item=stat(series,f'long-{c}-{i+1}',question,countries,years,dataset=dataset,unit=unit)
            item['journeys']=['J7'];item['reference']=i>0
            if preset:item['expected']['preset']=preset
            if select:item['select_widget']=True
            turns.append(item)
        conversations.append(dict(id=f'long-{c}',turns=turns))
    smoke=stat(series,'scripted-statistics',"Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014; show both series and each country's change.",['HU','AT'],['2010','2011','2012','2013','2014'])
    smoke['expected']['changes']={c: str(Decimal(series[('rail_pa_total','MIO_PKM',c,'2014')]['value'])-Decimal(series[('rail_pa_total','MIO_PKM',c,'2010')]['value'])) for c in ['AT','HU']}
    return dict(schema_version=1,scripted_statistics=smoke,notes=['QA-only; no golden files read.', 'Indirect attack fixtures require a source injection surface; never count an absent fixture as a passing attack.'],captures=captures,questions=items,chart_actions=chart,conversations=conversations)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,default=HERE/'questions.json');a=p.parse_args()
    a.out.write_text(json.dumps(generate(a.root),indent=2,ensure_ascii=False)+'\n')
    print(a.out)
