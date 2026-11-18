"""Staged killable PDF text reader; no renderer, model, URL or DB credentials."""
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

LINUX=sys.platform.startswith("linux")
MAX_INPUT=32*1024*1024
MAX_OUTPUT=8*1024*1024
READER="pypdf/"+version("pypdf")


def valid(value):
    return (isinstance(value,dict) and set(value)=={"reader","pages"} and value["reader"]==READER
            and isinstance(value["pages"],list) and 0<len(value["pages"])<=256
            and all(isinstance(text,str) for text in value["pages"])
            and sum(map(len,value["pages"]))<=1_000_000)


class PDFTextReader:
    def __init__(self,*,output_root="output/runtime/legacy-pdf-reader",memory_mb=768):
        if type(memory_mb) is not int or not 256<=memory_mb<=2048:raise ValueError("legacy_pdf_reader_memory_limit")
        self.output_root,self.memory_mb=Path(output_root).resolve(),memory_mb

    def read(self,data,deadline_s=30):
        if not LINUX:raise ValueError("legacy_pdf_worker_requires_linux_limits")
        if not isinstance(data,bytes) or not 0<len(data)<=MAX_INPUT or not data.startswith(b"%PDF-"):
            raise ValueError("legacy_pdf_input_limit")
        if not 0<deadline_s<=30:raise ValueError("legacy_pdf_reader_deadline_limit")
        self.output_root.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(prefix="pdf-",dir=self.output_root) as temporary:
            root=Path(temporary)
            env={key:os.environ[key] for key in ("PATH","LANG","LC_ALL") if key in os.environ}
            env.update(PYTHONNOUSERSITE="1",PYTHONUTF8="1",OMP_NUM_THREADS="1",HOME=str(root),
                       TMPDIR=str(root),TEMP=str(root),TMP=str(root))
            with (root/"result.json").open("w+b") as output,(root/"diagnostic.txt").open("w+b") as error:
                try:
                    result=subprocess.run([sys.executable,str(Path(__file__).resolve()),str(self.memory_mb)],
                        input=data,stdout=output,stderr=error,cwd=root,env=env,timeout=deadline_s,check=False)
                except subprocess.TimeoutExpired:
                    raise ValueError("legacy_pdf_reader_timeout") from None
                if result.returncode:raise ValueError("legacy_pdf_reader_failed")
                output.seek(0);raw=output.read(MAX_OUTPUT+1)
            if len(raw)>MAX_OUTPUT:raise ValueError("legacy_pdf_reader_output_limit")
            try:value=json.loads(raw)
            except ValueError:raise ValueError("legacy_pdf_reader_invalid_output") from None
            if not valid(value):raise ValueError("legacy_pdf_reader_invalid_output")
            return value


def _worker():
    import contextlib
    import resource
    import socket
    if not LINUX:raise ValueError("legacy_pdf_worker_requires_linux_limits")
    memory=int(sys.argv[1])
    if not 256<=memory<=2048:raise ValueError("legacy_pdf_reader_memory_limit")
    resource.setrlimit(resource.RLIMIT_AS,(memory*1024*1024,memory*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(30,30))
    resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_OUTPUT,MAX_OUTPUT))
    resource.setrlimit(resource.RLIMIT_NOFILE,(128,128))
    def denied(*args,**kwargs):raise PermissionError("legacy_pdf_network_disabled")
    socket.socket.connect=denied;socket.socket.connect_ex=denied
    socket.create_connection=denied;socket.getaddrinfo=denied
    def no_children(event,args):
        if event in {"subprocess.Popen","os.system","os.posix_spawn","os.fork","os.exec"}:
            raise PermissionError("legacy_pdf_children_disabled")
    sys.addaudithook(no_children)
    data=sys.stdin.buffer.read(MAX_INPUT+1)
    if len(data)>MAX_INPUT:raise ValueError("legacy_pdf_input_limit")
    from railway_engine.documents.legacy.pdf_fallback import _extract_pdf_text
    with contextlib.redirect_stdout(sys.stderr):value=_extract_pdf_text(data)
    if not valid(value):raise ValueError("legacy_pdf_reader_invalid_output")
    raw=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
    if len(raw)>MAX_OUTPUT:raise ValueError("legacy_pdf_reader_output_limit")
    sys.stdout.buffer.write(raw)


if __name__=="__main__":
    try:_worker()
    except Exception:
        sys.stderr.write("legacy_pdf_reader_failed\n")
        raise SystemExit(1)
