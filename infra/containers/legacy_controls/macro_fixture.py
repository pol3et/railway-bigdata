"""Owned test control: the only macro effect is one file in container tmpfs."""
from html import escape
from io import BytesIO
from zipfile import ZipFile, ZipInfo, ZIP_STORED, ZIP_DEFLATED

CODE = '''Sub OnOpen()
Dim f As Integer
f = FreeFile
Open "/work/macro-executed" For Output As #f
Print #f, "synthetic-control"
Close #f
End Sub
'''


def write_profile_control(profile):
    """Qualification image only: a known Basic macro in a fresh private profile."""
    standard=profile/"user/basic/Standard"
    standard.mkdir(parents=True)
    (profile/"user/basic/script.xlc").write_text(
        '<library:libraries xmlns:library="http://openoffice.org/2000/library">'
        '<library:library library:name="Standard" library:link="false"/></library:libraries>',encoding="utf-8")
    (standard/"script.xlb").write_text(
        '<library:library xmlns:library="http://openoffice.org/2000/library" library:name="Standard" '
        'library:readonly="false" library:passwordprotected="false"><library:element library:name="Module1"/></library:library>',encoding="utf-8")
    (standard/"Module1.xba").write_text(
        '<script:module xmlns:script="http://openoffice.org/2000/script" script:name="Module1" '
        'script:language="StarBasic">'+escape(CODE)+'</script:module>',encoding="utf-8")


def create_macro_control():
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:script="urn:oasis:names:tc:opendocument:xmlns:script:1.0" '
          'xmlns:ooo="http://openoffice.org/2004/office" '
          'xmlns:dom="http://www.w3.org/2001/xml-events" '
          'xmlns:xlink="http://www.w3.org/1999/xlink"')
    content = ('<office:document-content '+ns+' office:version="1.3"><office:scripts><office:event-listeners>'
        '<script:event-listener script:language="ooo:script" script:event-name="dom:load" '
        'xlink:href="vnd.sun.star.script:Standard.Module1.OnOpen?language=Basic&amp;location=document" xlink:type="simple"/>'
        '</office:event-listeners></office:scripts><office:automatic-styles/><office:body><office:text>'
        '<text:p>Synthetic macro control; no publisher data.</text:p></office:text></office:body></office:document-content>')
    members = {
        "mimetype":"application/vnd.oasis.opendocument.text", "content.xml":content,
        "Basic/script-lc.xml":'<library:libraries xmlns:library="http://openoffice.org/2000/library"><library:library library:name="Standard" library:link="false"/></library:libraries>',
        "Basic/Standard/script-lb.xml":'<library:library xmlns:library="http://openoffice.org/2000/library" library:name="Standard" library:readonly="false" library:passwordprotected="false"><library:element library:name="Module1"/></library:library>',
        "Basic/Standard/Module1.xml":'<script:module xmlns:script="http://openoffice.org/2000/script" script:name="Module1" script:language="StarBasic">'+escape(CODE)+'</script:module>',
    }
    manifest = ('<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3">'
        '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
        + ''.join('<manifest:file-entry manifest:full-path="'+path+'" manifest:media-type="text/xml"/>'
                  for path in members if path != "mimetype") + '</manifest:manifest>')
    members["META-INF/manifest.xml"] = manifest
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for path, value in members.items():
            info = ZipInfo(path, (2026,1,1,0,0,0))
            info.compress_type = ZIP_STORED if path == "mimetype" else ZIP_DEFLATED
            archive.writestr(info, value.encode("utf-8"))
    return buffer.getvalue()
