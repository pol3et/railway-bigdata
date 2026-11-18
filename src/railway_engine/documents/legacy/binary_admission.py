"""Bounded conservative BIFF8/PPT markers; not a full Office macro detector."""
import struct

MAX_BYTES=32*1024*1024
MAX_RECORDS=100_000
MAX_DEPTH=32


def check_workbook(data):
    if (not isinstance(data,bytes) or not 20<=len(data)<=MAX_BYTES or
        struct.unpack_from("<HHHH",data,0)!=(0x0809,16,0x0600,0x0005)):
        raise ValueError("legacy_biff8_required")
    position=count=0
    stack=[]
    sheets=[]
    while position<len(data):
        if len(data)-position<4:raise ValueError("legacy_biff_truncated")
        tag,size=struct.unpack_from("<HH",data,position)
        if tag==size==0 and not stack and not data[position:].strip(b"\0"):
            break
        end=position+4+size
        count+=1
        if end>len(data) or count>MAX_RECORDS:raise ValueError("legacy_biff_record_limit")
        payload=data[position+4:end]
        if tag==0x002F:raise ValueError("legacy_biff_encrypted")
        if tag==0x0809:
            if size!=16:raise ValueError("legacy_biff_bof")
            version,kind=struct.unpack_from("<HH",payload)
            if version!=0x0600 or kind not in {0x0005,0x0010,0x0020}:
                raise ValueError("legacy_biff_unsupported_substream")
            if kind==0x0005 and position!=0:raise ValueError("legacy_biff_bof")
            stack.append(kind)
            if len(stack)>MAX_DEPTH:raise ValueError("legacy_biff_nesting_limit")
        elif not stack:
            raise ValueError("legacy_biff_outside_substream")
        elif tag==0x0085:
            if size<8 or payload[5] not in {0,2}:raise ValueError("legacy_biff_macro_sheet")
            sheets.append((struct.unpack_from("<I",payload)[0],payload[5]))
        elif tag==0x000A:
            if size:raise ValueError("legacy_biff_eof")
            stack.pop()
        position=end
    if stack or not sheets:raise ValueError("legacy_biff_incomplete")
    for offset,kind in sheets:
        expected=0x0010 if kind==0 else 0x0020
        if (offset+8>len(data) or struct.unpack_from("<HHHH",data,offset)!=(0x0809,16,0x0600,expected)):
            raise ValueError("legacy_biff_sheet_binding")


def check_presentation(user,data):
    if (not isinstance(user,bytes) or not isinstance(data,bytes) or not 28<=len(user)<=4096
        or not 8<=len(data)<=MAX_BYTES):
        raise ValueError("legacy_ppt_header")
    flags,tag,length=struct.unpack_from("<HHI",user)
    size,token,edit=struct.unpack_from("<III",user,8)
    if (flags!=0 or tag!=0x0FF6 or length>len(user)-8 or length<20 or size!=20
        or token!=0xE391C05F or edit+8>len(data)):
        raise ValueError("legacy_ppt_encryption_or_header")
    edit_flags,edit_tag,edit_size=struct.unpack_from("<HHI",data,edit)
    if edit_tag!=0x0FF5 or edit+8+edit_size>len(data):raise ValueError("legacy_ppt_edit_binding")
    count=0
    def walk(start,end,depth):
        nonlocal count
        if depth>MAX_DEPTH:raise ValueError("legacy_ppt_nesting_limit")
        position=start
        while position<end:
            if end-position<8:raise ValueError("legacy_ppt_truncated")
            flags,tag,size=struct.unpack_from("<HHI",data,position)
            finish=position+8+size
            count+=1
            if finish>end or count>MAX_RECORDS:raise ValueError("legacy_ppt_record_limit")
            if tag==0x2F14:raise ValueError("legacy_ppt_encrypted")
            if tag==0x0400 and (flags!=2 or size!=12 or struct.unpack_from("<I",data,position+12)[0]!=0):
                raise ValueError("legacy_ppt_vba_project")
            if flags&0xF==0xF:walk(position+8,finish,depth+1)
            position=finish
    walk(0,len(data),0)
