import hashlib
import json

from .conftest import MemoryStorage, synthetic_pdf
from railway_engine.documents.parse.contracts import validate


def scan(config, words, text=""):
    from railway_engine.documents.tables import ScanReader
    data = synthetic_pdf(text)
    storage = MemoryStorage(data)
    calls = []
    def backend(image, config):
        calls.append(config)
        return words
    reader = ScanReader(storage, actor_context={}, run_id="00000000-0000-4000-8000-000000000001",
                        source_id="00000000-0000-4000-8000-000000000002", backend=backend)
    result = reader.read_scan_page(hashlib.sha256(data).hexdigest(),1,config)
    return result, storage, calls


def test_scan_word_confidence_and_diacritics(ocr_config):
    result,store,calls = scan(ocr_config,[dict(text="árvíztűrő",bbox=[100,100,400,150],confidence=92),
                                       dict(text="tükörfúrógép",bbox=[410,100,750,150],confidence=88)])
    assert calls[0]["languages"] == ["hun","deu","eng"]
    assert result["mean_conf"] == 90
    assert result["words"][0]["text"] == "árvíztűrő"
    assert result["blocks"][0]["strength"] == "ocr_read"
    assert json.loads(store.data[result["word_artifact_sha"]])["words"] == result["words"]
    assert store.metadata[0]["source_artifact_sha"]
    validate("internal-ports",result,"ScanPageResult")


def test_born_digital_not_ocred(ocr_config):
    result,store,calls = scan(ocr_config,[],text="Born digital evidence 123.45 EUR")
    assert calls == [] and store.metadata == []
    assert result["status"] == "unsupported_reader"


def test_low_confidence_not_verdict_evidence(ocr_config):
    from railway_engine.documents.tables import verdict_eligible
    result,_,_ = scan(ocr_config,[dict(text="cost",bbox=[100,100,200,150],confidence=50)])
    assert result["status"] == "needs_review"
    assert "low_ocr_confidence" in result["blocks"][0]["flags"]
    assert not verdict_eligible("ocr_read", "accepted", "original_bytes")
    assert not verdict_eligible("text_layer_verified", "needs_review", "original_bytes")
    assert verdict_eligible("text_layer_verified", "accepted", "original_bytes")


def test_accent_errors_are_flagged_not_repaired(ocr_config):
    result,_,_ = scan(ocr_config,[dict(text="tûrõ",bbox=[100,100,200,150],confidence=99)])
    assert result["status"] == "needs_review"
    assert result["words"][0]["text"] == "tûrõ"


def test_empty_scan_stays_reviewable(ocr_config):
    result,store,_ = scan(ocr_config,[])
    assert result["status"] == "needs_review" and result["mean_conf"] is None
    assert result["word_artifact_sha"] in store.data
