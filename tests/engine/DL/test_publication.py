import threading
import time
import pytest


def test_stage_one_cannot_publish_without_evpub(capture):
    from railway_engine.documents.load.service import load, PublicationUnavailable
    with pytest.raises(PublicationUnavailable, match='evpub'):
        load(capture['config'], connection=None, storage=None, cancel=threading.Event(), deadline=time.monotonic()+10)
    assert not (capture['manifest'].parent/'output'/'loaded.json').exists()
