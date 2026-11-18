"""Owned byte-level marker controls, not executable macros or encrypted corpora."""
from io import BytesIO
from pathlib import Path
import struct

import olefile
import pytest

FIXTURES=Path(__file__).resolve().parents[3]/"tests/fixtures/legacy"


def stream(extension,name):
    with olefile.OleFileIO(BytesIO((FIXTURES/("synthetic."+extension)).read_bytes())) as doc:
        return doc.openstream(name).read()


def records(data):
    offset=0
    while offset<len(data):
        tag,size=struct.unpack_from("<HH",data,offset)
        yield offset,tag,size
        offset+=4+size


def test_real_owned_workbook_and_presentation_headers_pass():
    from railway_engine.documents.legacy.binary_admission import check_workbook,check_presentation
    check_workbook(stream("xls","Workbook"))
    check_presentation(stream("ppt","Current User"),stream("ppt","PowerPoint Document"))


@pytest.mark.parametrize("case",["filepass","macro_sheet","vba_sheet","macro_bof","truncated","old_biff"])
def test_workbook_refuses_encryption_macro_markers_and_malformed_streams(case):
    from railway_engine.documents.legacy.binary_admission import check_workbook
    data=bytearray(stream("xls","Workbook"))
    sheet=next(offset for offset,tag,size in records(data) if tag==0x0085)
    if case=="filepass":struct.pack_into("<H",data,20,0x002F)
    elif case in {"macro_sheet","vba_sheet"}:data[sheet+4+5]=1 if case=="macro_sheet" else 6
    elif case=="macro_bof":
        offset=next(offset for offset,tag,size in records(data) if tag==0x0809 and offset>0)
        struct.pack_into("<H",data,offset+6,0x0040)
    elif case=="truncated":data=data[:-1]
    else:struct.pack_into("<H",data,4,0x0500)
    with pytest.raises(ValueError,match="legacy_"):check_workbook(bytes(data))


@pytest.mark.parametrize("case",["encrypted_token","crypto_record","vba_flag","truncated","bad_edit"])
def test_presentation_refuses_encryption_macro_markers_and_malformed_streams(case):
    from railway_engine.documents.legacy.binary_admission import check_presentation
    user=bytearray(stream("ppt","Current User"))
    data=stream("ppt","PowerPoint Document")
    if case=="encrypted_token":struct.pack_into("<I",user,12,0xF3D1C4DF)
    elif case=="crypto_record":data+=struct.pack("<HHI",0,0x2F14,0)
    elif case=="vba_flag":data+=struct.pack("<HHI",2,0x0400,12)+struct.pack("<III",1,1,2)
    elif case=="truncated":data=data[:-1]
    else:struct.pack_into("<I",user,16,len(data)+1)
    with pytest.raises(ValueError,match="legacy_"):check_presentation(bytes(user),data)


@pytest.mark.parametrize("kind",["xls","ppt"])
def test_record_count_caps_refuse_without_allocating_a_large_file(kind,monkeypatch):
    import railway_engine.documents.legacy.binary_admission as guards
    monkeypatch.setattr(guards,"MAX_RECORDS",1)
    with pytest.raises(ValueError,match="legacy_.*record_limit"):
        if kind=="xls":guards.check_workbook(stream("xls","Workbook"))
        else:guards.check_presentation(stream("ppt","Current User"),stream("ppt","PowerPoint Document"))


def test_nested_presentation_records_respect_depth_cap(monkeypatch):
    import railway_engine.documents.legacy.binary_admission as guards
    monkeypatch.setattr(guards,"MAX_DEPTH",0)
    with pytest.raises(ValueError,match="legacy_ppt_nesting_limit"):
        guards.check_presentation(stream("ppt","Current User"),stream("ppt","PowerPoint Document"))


def test_sheet_offset_must_point_to_its_own_bof():
    from railway_engine.documents.legacy.binary_admission import check_workbook
    data=bytearray(stream("xls","Workbook"))
    sheet=next(offset for offset,tag,size in records(data) if tag==0x0085)
    struct.pack_into("<I",data,sheet+4,len(data)+1)
    with pytest.raises(ValueError,match="legacy_biff_sheet_binding"):check_workbook(bytes(data))


@pytest.mark.parametrize("case",["xls_encrypted","xls_macro","ppt_encrypted","ppt_crypto"])
def test_full_ole_admission_refuses_markers_before_a_converter_can_start(case):
    from railway_engine.documents.legacy.boundary import classify
    extension="xls" if case.startswith("xls") else "ppt"
    memory=BytesIO((FIXTURES/("synthetic."+extension)).read_bytes())
    # Only this in-memory copy is edited; original fixture bytes stay immutable.
    with olefile.OleFileIO(memory,write_mode=True) as document:
        name="Workbook" if extension=="xls" else ("Current User" if case=="ppt_encrypted" else "PowerPoint Document")
        data=bytearray(document.openstream(name).read())
        if case=="xls_encrypted":struct.pack_into("<H",data,20,0x002F)
        elif case=="xls_macro":
            offset=next(offset for offset,tag,size in records(data) if tag==0x0085)
            data[offset+9]=1
        elif case=="ppt_encrypted":struct.pack_into("<I",data,12,0xF3D1C4DF)
        else:struct.pack_into("<H",data,2,0x2F14)
        document.write_stream(name,bytes(data))
    mime="application/vnd.ms-excel" if extension=="xls" else "application/vnd.ms-powerpoint"
    with pytest.raises(ValueError,match="legacy_ole_type_or_safety"):classify(memory.getvalue(),mime)
