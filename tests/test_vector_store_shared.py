"""The backend and the MCP tool bridge are separate processes over one memory store."""

import shutil
import sys
import uuid
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import utils.vector_store as vs  # noqa: E402

pytestmark = pytest.mark.skipif(not vs.TURBOVEC_AVAILABLE, reason="turbovec not installed")


class _HashEmbedding:
    def embed(self, texts):
        out = np.zeros((len(texts), vs.DEFAULT_EMBEDDING_DIM), dtype=np.float32)
        for i, text in enumerate(texts):
            for ch in text:
                out[i, ord(ch) % vs.DEFAULT_EMBEDDING_DIM] += 1.0
            out[i] /= np.linalg.norm(out[i]) or 1.0
        return out


@pytest.fixture
def store_dir(monkeypatch):
    d = ROOT / "storage" / "temp" / f"vs-shared-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True)
    base = d / "agent_memory"
    monkeypatch.setattr(vs, "MEMORY_INDEX_FILE", base.with_suffix(".tvim"))
    monkeypatch.setattr(vs, "MEMORY_META_FILE", base.with_suffix(".meta.json"))
    monkeypatch.setattr(vs, "MEMORY_LOCK_FILE", base.with_suffix(".lock"))
    monkeypatch.setattr(vs, "LOCAL_MEMORY_FILE", d / "memories.json")
    monkeypatch.setattr(vs, "_invalidate_graph_snapshots", lambda: None)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _store():
    s = vs.VectorStoreManager()
    s._embedding_fn = _HashEmbedding()
    return s


def test_writes_from_one_process_are_visible_and_not_clobbered(store_dir):
    backend, bridge = _store(), _store()
    seed = backend.add_memory("seed fact")

    saved = bridge.add_memory("用户的代号是「海盐-77」。", {"type": "fact"})
    assert {m["id"] for m in backend.get_all_memories()} == {seed, saved}
    assert backend.search_memory("海盐-77", k=1)[0]["id"] == saved

    assert backend.delete_memory(saved)
    bridge.add_memory("another fact")
    ids = {m["id"] for m in _store().get_all_memories()}
    assert saved not in ids and seed in ids and len(ids) == 2
    assert bridge.find_by_content_hash("用户的代号是「海盐-77」。") is None
