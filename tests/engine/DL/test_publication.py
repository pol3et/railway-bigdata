import threading
import time
import pytest


def test_publication_requires_explicit_connection_and_storage(capture):
    from railway_engine.documents.load.service import load, PublicationUnavailable
    with pytest.raises(PublicationUnavailable, match='explicit'):
        load(capture['config'], connection=None, storage=None, cancel=threading.Event(), deadline=time.monotonic()+10)
    assert not (capture['manifest'].parent/'output'/'loaded.json').exists()
