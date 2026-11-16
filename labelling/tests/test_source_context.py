"""Provenance excerpts come from hash-verified captures; nothing is invented."""
import hashlib
import json
from labelling.source_context import capture_path, catalogue_title, excerpt, file_title

EUROSTAT = ('DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\n'
            + ''.join(f'X,1,A,MIO_PKM,AT,{y},{100 + y - 2000},,\n' for y in range(2000, 2012))
            + 'X,1,A,MIO_PKM,HU,2010,7653,,\nX,1,A,MIO_PKM,HU,2015,,,C\n').encode('utf-8-sig')


def test_series_window_highlights_only_the_cited_cell():
    loc = dict(selector_type='csv_cell', encoding='utf-8-sig', column='OBS_VALUE', key=dict(TIME_PERIOD='2005', freq='A', geo='AT', unit='MIO_PKM'))
    x = excerpt(EUROSTAT, loc, '105')
    assert x['kind'] == 'table' and x['cell_matches'] and x['time_column'] == 'TIME_PERIOD'
    assert [r['cells'][3] for r in x['rows']] == ['2002', '2003', '2004', '2005', '2006', '2007', '2008']
    assert [r['row'] for r in x['rows'] if r['highlight']] == [6]
    assert x['columns'] == ['freq', 'geo', 'unit', 'TIME_PERIOD', 'OBS_VALUE', 'OBS_FLAG', 'CONF_STATUS']
    suppressed = excerpt(EUROSTAT, loc | dict(key=dict(TIME_PERIOD='2015', freq='A', geo='HU', unit='MIO_PKM')), '')
    assert all(r['cells'][1] == 'HU' for r in suppressed['rows']) and suppressed['rows'][-1]['cells'][-1] == 'C'
    assert excerpt(EUROSTAT, loc, '999')['cell_matches'] is False
    assert excerpt(EUROSTAT, loc | dict(key=dict(TIME_PERIOD='1990', freq='A', geo='AT', unit='MIO_PKM')), None) is None


def test_semicolon_file_with_title_line():
    data = ('24.1. Interurban passenger transport;;\nYear;Passengers, million train;Passenger kilometres, million train\n'
            '2010;140,5;7 692\n2011;145,7;7 806\n').encode('iso-8859-2')
    assert file_title(data, 'iso-8859-2') == '24.1. Interurban passenger transport'
    x = excerpt(data, dict(selector_type='csv_cell', encoding='iso-8859-2', column='Passenger kilometres, million train', key=dict(Year='2011')), '7 806')
    assert x['columns'] == ['Year', 'Passenger kilometres, million train'] and x['rows'][-1] == dict(row=2, cells=['2011', '7 806'], highlight=True)
    assert file_title(EUROSTAT, 'utf-8-sig') is None


def test_record_omits_long_text_and_keeps_recorded_links():
    data = ('"PROJECT_NUMBER","PROJECT_DESCRIPTION","PROJECT_EU_FUNDING","PROJECT_FICHE_LINK","PROJECT_URL"\n'
            f'"1","{"x" * 400}","25","https://example.invalid/f.pdf",""\n"2","multi\nline","30","",""\n').encode()
    x = excerpt(data, dict(selector_type='csv_cell', encoding='utf-8', column='PROJECT_EU_FUNDING', key=dict(PROJECT_NUMBER='2')), '30')
    assert x['kind'] == 'record' and x['row'] == 2 and ['PROJECT_EU_FUNDING', '30', True] in x['fields'] and x['links'] == []
    first = excerpt(data, dict(selector_type='csv_cell', encoding='utf-8', column='PROJECT_EU_FUNDING', key=dict(PROJECT_NUMBER='1')), '25')
    assert first['omitted_fields'] == ['PROJECT_DESCRIPTION'] and first['links'] == [dict(label='PROJECT_FICHE_LINK', url='https://example.invalid/f.pdf')]


def test_catalogue_title_and_verified_capture_lookup(tmp_path):
    toc = (b'<nt:tree xmlns:nt="urn:x"><nt:leaf type="dataset"><nt:title language="fr">Voyageurs</nt:title>'
           b'<nt:title language="en">Passengers transported</nt:title><nt:code>rail_pa_total</nt:code></nt:leaf></nt:tree>')
    assert catalogue_title(toc, 'rail_pa_total') == 'Passengers transported' and catalogue_title(toc, 'other') is None
    sha = hashlib.sha256(EUROSTAT).hexdigest()
    good, bad = tmp_path / 'good', tmp_path / 'bad'
    for root, body in ((bad, b'tampered'), (good, EUROSTAT)):
        path = root / 'sha256' / sha[:2] / sha[2:4] / sha
        path.parent.mkdir(parents=True)
        path.write_bytes(body)
    assert capture_path([bad], sha) is None
    assert capture_path([bad, good], sha) == good / 'sha256' / sha[:2] / sha[2:4] / sha
    assert json.dumps(excerpt(EUROSTAT, dict(selector_type='passage'), None)) == 'null'
