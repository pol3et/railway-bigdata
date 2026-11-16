"""Reusable local query encoder whose process cannot outlive its caller's budget."""
import multiprocessing
import threading
import time

from railway_engine.documents.search.embeddings import LocalEmbedder, MODEL, REVISION, DIMENSION, checked_vector


class EmbeddingUnavailable(RuntimeError):
    pass


def _serve(pipe, root, factory):
    try:
        encoder = factory(root)
        while True:
            texts = pipe.recv()
            if texts is None: break
            try:
                pipe.send([checked_vector(v) for v in encoder.encode(texts)])
            except Exception:
                pipe.send(None)
    except (EOFError, BrokenPipeError, OSError):
        pass
    except Exception:
        try: pipe.send(None)
        except (OSError, EOFError): pass
    finally:
        pipe.close()


class BoundedEmbedder:
    model, revision, dimension = MODEL, REVISION, DIMENSION

    def __init__(self, root, *, deadline, cancel, factory=LocalEmbedder):
        self.root, self.deadline, self.cancel, self.factory = str(root), deadline, cancel, factory
        self.process = self.pipe = None
        self.unavailable = False
        self.lock = threading.Lock()

    def _stopped(self):
        return self.cancel.is_set() or time.monotonic() >= self.deadline

    def encode(self, texts):
        texts = list(texts)
        if len(texts) != 1 or not isinstance(texts[0], str) or not 1 <= len(texts[0]) <= 240:
            raise ValueError('One bounded query is required')
        while not self.lock.acquire(timeout=.025):
            if self._stopped():
                raise EmbeddingUnavailable('Query embedding budget exhausted')
        try:
            if self.unavailable or (self.process is not None and self.pipe is None):
                raise EmbeddingUnavailable('Local query encoder is closed')
            if self._stopped(): raise EmbeddingUnavailable('Query embedding stopped')
            if self.process is None:
                context = multiprocessing.get_context('spawn')
                self.pipe, child = context.Pipe()
                self.process = context.Process(target=_serve, args=(child, self.root, self.factory), daemon=True)
                self.process.start(); child.close()
            self.pipe.send(texts)
            while not self._stopped():
                if self.pipe.poll(min(.025, max(0, self.deadline-time.monotonic()))):
                    values = self.pipe.recv()
                    if values is None or len(values) != 1:
                        raise EmbeddingUnavailable('Local query encoding failed')
                    return [checked_vector(values[0])]
                if not self.process.is_alive():
                    raise EmbeddingUnavailable('Local query encoder stopped')
            raise EmbeddingUnavailable('Query embedding budget exhausted')
        except (OSError, EOFError, ValueError, EmbeddingUnavailable):
            self.unavailable = True
            self.close()
            raise EmbeddingUnavailable('Query embeddings unavailable; use the named keyword fallback') from None
        finally:
            self.lock.release()

    def close(self):
        if self.process is not None:
            if self.process.is_alive():
                self.process.terminate(); self.process.join(.2)
            if self.process.is_alive():
                self.process.kill(); self.process.join(.2)
        if self.pipe is not None:
            self.pipe.close(); self.pipe = None

    def __enter__(self): return self
    def __exit__(self, *exc): self.close()
