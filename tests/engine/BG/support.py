"""Retained public extracts with explicitly synthetic, complete metadata."""
from pathlib import Path
import hashlib
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / 'tests/fixtures/A'


def fixture_inputs(dataset='rail_pa_total', *, revision=False):
    from railway_engine.acquisition.stats.parser import parse_bytes
    filename = {'rail_pa_total': 'annual.csv', 'rail_pa_quartal': 'quarterly.csv', 'sza0016': 'national.csv'}[dataset]
    data = (FIXTURES / filename).read_bytes()
    if revision:
        data = data.replace(b',10263,', b',10264,', 1)
    batch = parse_bytes(data, dataset)
    if dataset == 'sza0016':
        return {'data': data}
    structure = ET.Element('Structure', fixture='synthetic BG metadata; not a publisher capture')
    dsd = ET.SubElement(structure, 'DataStructure', id=dataset.upper())
    for dim in ('freq', 'unit', 'geo'):
        dimension = ET.SubElement(dsd, 'Dimension', id=dim)
        representation = ET.SubElement(dimension, 'LocalRepresentation')
        enumeration = ET.SubElement(representation, 'Enumeration')
        ET.SubElement(enumeration, 'Ref', id='CL_' + dim.upper(), agencyID='ESTAT', version='1.0', **{'class': 'Codelist'})
        codes = ET.SubElement(structure, 'Codelist', id='CL_' + dim.upper(), agencyID='ESTAT', version='1.0')
        for code in sorted({c.dimensions[dim] for c in batch.cells}):
            ET.SubElement(codes, 'Code', id=code)
    ET.SubElement(dsd, 'TimeDimension', id='TIME_PERIOD')
    toc = ET.Element('leaf', fixture='synthetic BG count for retained extract')
    for key, value in {'code': dataset, 'values': batch.counters['source_values'], 'lastUpdate': '2026-11-16', 'lastModified': '2026-11-16', 'dataStart': min(c.period for c in batch.cells), 'dataEnd': max(c.period for c in batch.cells)}.items():
        ET.SubElement(toc, key).text = str(value)
    return {'data': data, 'toc': ET.tostring(toc), 'structure': ET.tostring(structure)}


def hashes(inputs):
    return {role: hashlib.sha256(body).hexdigest() for role, body in inputs.items()}
