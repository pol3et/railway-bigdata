"""Staged operator orchestration; normal jobs only consume retained results."""
import base64
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from railway_engine.documents.legacy.boundary import (LegacyConverter,POLICY,MAX_RESPONSE,
    classify,isolated_command,minimal_environment,sha)

from .native_failure import native_failure_proof
from .reader_conversion import ReaderFallbackConversion,validate_reader_fallback


class OperatorConverter(LegacyConverter):
    def convert(self,data,mime,*,allow_pdf=False,reader=None,reader_version=None):
        native=super().convert(data,mime,allow_pdf=allow_pdf)
        if not allow_pdf or native.receipt["mode"]!="native":return native
        proof=native_failure_proof(data,mime,native,reader=reader,reader_version=reader_version)
        if proof is None:return native
        extension,*_=classify(data,mime)
        self.output_root.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(prefix="legacy-",dir=self.output_root) as temporary:
            root=Path(temporary).resolve()
            if not root.is_relative_to(self.output_root):raise ValueError("legacy_output_root_binding")
            root.chmod(0o755)
            source=root/("input."+extension);source.write_bytes(data);source.chmod(0o644)
            command=isolated_command(self.image,root,extension,"rail-legacy-"+uuid4().hex)
            command.append("--native-reader-failure="+base64.urlsafe_b64encode(json.dumps(proof,separators=(",",":")).encode()).decode())
            raw=self.invoke(command,timeout=POLICY["wall_seconds"],limit=MAX_RESPONSE,env=minimal_environment())
        try:
            if len(raw)>MAX_RESPONSE:raise ValueError()
            result=json.loads(raw)
            if set(result)!={"version","original_sha256","converted_sha256","converted_media_type","converter_version","mode","native_failure","content"}:
                raise ValueError()
            pdf=base64.b64decode(result.pop("content"),validate=True)
            if (result["version"]!="legacy-conversion/2" or result["original_sha256"]!=sha(data)
                or result["native_failure"]!=proof or result["mode"]!="pdf_fallback"
                or result["converted_media_type"]!="application/pdf"):
                raise ValueError()
            receipt=dict(result,original_media_type=mime,image_digest=self.image,policy=deepcopy(POLICY),
                         effective_strength="text_layer_unchecked",numeric_eligibility="unqualified")
            fallback=ReaderFallbackConversion(pdf,receipt,native.converted)
            validate_reader_fallback(data,fallback)
            return fallback
        except Exception:
            raise ValueError("legacy_pdf_response_invalid") from None
