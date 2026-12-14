"""A bounded Linux child; native reading never launches a renderer or model.

Production workers also run under the deployment's memory and no-network caps.
Windows can run the retained-fixture backend tests directly, but this adapter
fails closed there because POSIX CPU/address-space limits are unavailable.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from railway_engine.documents.parse.readers import ReaderUnavailable

from .admission import MAX_BYTES, admit

LINUX_LIMITS = sys.platform.startswith("linux")
MAX_OUTPUT = 16 * 1024 * 1024


class NativeReader:
    def __init__(self, *, output_root="output/runtime/native-reader", memory_mb=4096):
        if type(memory_mb) is not int or not 256 <= memory_mb <= 4096:
            raise ValueError("native_reader_memory_limit")
        self.output_root, self.memory_mb = Path(output_root).resolve(), memory_mb

    def read(self, data, media_type, deadline_s=60):
        if not LINUX_LIMITS:
            raise ReaderUnavailable("native_worker_requires_linux_limits")
        if not 0 < deadline_s <= 60:
            raise ValueError("native_reader_deadline_limit")
        spec = admit(data, media_type)
        self.output_root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="native-", dir=self.output_root) as temporary:
            root = Path(temporary)
            env = {k:os.environ[k] for k in ["PATH", "LANG", "LC_ALL"] if k in os.environ}
            env.update(OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
                       TOKENIZERS_PARALLELISM="false", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                       HF_HUB_DISABLE_TELEMETRY="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1",
                       TMPDIR=str(root), TEMP=str(root), TMP=str(root), HOME=str(root))
            with (root / "result.json").open("w+b") as out, (root / "diagnostic.txt").open("w+b") as error:
                try:
                    process = subprocess.run(
                        [sys.executable, "-m", __name__, spec.media_type, str(self.memory_mb)],
                        input=data, stdout=out, stderr=error, cwd=root, env=env,
                        timeout=deadline_s, check=False,
                    )
                except subprocess.TimeoutExpired:
                    raise ReaderUnavailable("native_reader_timeout") from None
                if process.returncode:
                    raise ReaderUnavailable("native_reader_failed")
                out.seek(0)
                raw = out.read(MAX_OUTPUT + 1)
            if len(raw) > MAX_OUTPUT:
                raise ReaderUnavailable("native_reader_output_limit")
            try:
                result = json.loads(raw)
                if result["pipeline"] != "SimplePipeline" or result["model_calls"] != 0:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise ReaderUnavailable("native_reader_invalid_output") from None
            return result


def _worker():
    import contextlib
    import resource
    import socket
    import warnings

    if not LINUX_LIMITS:
        raise ReaderUnavailable("native_worker_requires_linux_limits")
    memory = int(sys.argv[2]) * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))

    def denied(*args, **kwargs):
        raise PermissionError("native_reader_network_disabled")
    socket.socket.connect = denied
    socket.socket.connect_ex = denied
    socket.create_connection = denied
    socket.getaddrinfo = denied

    def no_children(event, args):
        if event in {"subprocess.Popen", "os.system", "os.posix_spawn", "os.fork", "os.exec"}:
            raise PermissionError("native_reader_children_disabled")
    sys.addaudithook(no_children)
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 20_000_000
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("native_input_size_limit")
    from .docling_reader import convert_native
    with contextlib.redirect_stdout(sys.stderr):
        result = convert_native(data, sys.argv[1])
    raw = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
    if len(raw) > MAX_OUTPUT:
        raise ValueError("native_reader_output_limit")
    sys.stdout.buffer.write(raw)


if __name__ == "__main__":
    try:
        _worker()
    except Exception:
        # No backend exceptions, stack traces, URLs or source text in job logs.
        sys.stderr.write("native_reader_failed\n")
        sys.exit(1)
