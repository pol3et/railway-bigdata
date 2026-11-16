"""Adversarial changes to retained bytes; late-row errors catch partial ingestion."""
import csv
import io
import xml.etree.ElementTree as ET
import zipfile

from tests.engine.A.oracle import MANIFEST, capture, metadata

CASES = ('header', 'title', 'dsd_order', 'xml_entity', 'unknown_unit', 'invalid_geo',
         'duplicate', 'period', 'number', 'flags', 'encoding', 'bom', 'toc_count',
         'missing_codelists', 'publication_conflict', 'json_sparse', 'json_reordered',
         'xlsx_uncached')


def changed_inputs(case):
    inputs = {e['item_key']: capture(e) for e in MANIFEST['datasets']}
    inputs.update({e['item_key']: metadata(e) for e in MANIFEST['metadata']})
    key = 'rail_pa_quartal:data'
    if case == 'title':
        key = 'sza0016:data'
        inputs[key] = inputs[key].replace(b'Interurban', b'Changed', 1)
    elif case == 'header':
        inputs[key] = inputs[key].replace(b'OBS_FLAG', b'NEW_FLAG', 1)
    elif case in ('encoding', 'bom'):
        inputs[key] = (b'\xff' if case == 'encoding' else b'\xff\xfe') + inputs[key]
    elif case in ('dsd_order', 'xml_entity', 'missing_codelists'):
        key = 'rail_pa_quartal:structure'
        if case == 'dsd_order':
            root = ET.fromstring(inputs[key])
            dimensions = next(n for n in root.iter() if n.tag.split('}')[-1] == 'DimensionList')
            children = list(dimensions)
            dimensions[:] = [children[1], children[0], *children[2:]]
            inputs[key] = ET.tostring(root)
        elif case == 'xml_entity':
            inputs[key] = b'<!DOCTYPE x [<!ENTITY x SYSTEM "file:///not-read">]>' + inputs[key]
        else:
            root = ET.fromstring(inputs[key])
            for parent in root.iter():
                for child in list(parent):
                    if child.tag.split('}')[-1] == 'Codelist': parent.remove(child)
            inputs[key] = ET.tostring(root)
    elif case == 'toc_count':
        inputs['eurostat:toc'] = inputs['eurostat:toc'].replace(b'>5324<', b'>5325<')
    elif case in ('json_sparse', 'json_reordered', 'xlsx_uncached'):
        # These formats are unsupported by v1. This proves refusal only, not PR4 conformance.
        inputs[key] = {
            'json_sparse': b'{"class":"dataset","id":["time"],"size":[2],"value":{"1":12}}',
            'json_reordered': b'{"value":{"1":12},"size":[2],"id":["time"],"class":"dataset"}',
            'xlsx_uncached': b'PK\x03\x04<worksheet><c r="A1"><f>1+1</f></c></worksheet>',
        }[case]
        if case == 'xlsx_uncached':
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>')
                archive.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1"><f>1+1</f></c></row></sheetData></worksheet>')
            inputs[key] = output.getvalue()
    elif case not in ('publication_conflict', 'clean'):
        rows = list(csv.reader(io.StringIO(inputs[key].decode('utf-8-sig'))))
        if case == 'duplicate': rows.append(rows[-1])
        else:
            column, value = {'unknown_unit': ('unit', 'UNKNOWN'), 'invalid_geo': ('geo', '?'),
                'period': ('TIME_PERIOD', '2024-Q5'), 'number': ('OBS_VALUE', 'NaN'),
                'flags': ('CONF_STATUS', 'C')}[case]
            rows[-1][rows[0].index(column)] = value
            if case == 'flags': rows[-1][rows[0].index('OBS_VALUE')] = '12'
        output = io.StringIO(newline=''); csv.writer(output).writerows(rows)
        inputs[key] = output.getvalue().encode()
    return inputs
