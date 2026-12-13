

def test_vector_sync_adds_new_sources_to_existing_collection(tmp_path, monkeypatch):
    """已有索引时新增的资料也必须进向量库。

    早先是 `if collection.count() == 0: _index()`，容器重启时 collection 里
    已经有旧数据，判断直接跳过，新加进 knowledge 的文件永远进不了向量那一路，
    只有关键词能召回。这里用假 collection 钉住增量补齐的行为。
    """
    from app.integrations import chroma_client

    doc = tmp_path / "new_source.md"
    doc.write_text(
        """---
source_id: KB_TEST_NEW
title: 新增测验资料
dimensions: [lifestyle]
---

## 一节

每天蛋白质按每公斤体重一点四到二点零克安排。
""",
        encoding="utf-8",
    )

    class FakeCollection:
        def __init__(self, existing: list[dict]):
            self._metas = existing
            self.added: list[str] = []

        def count(self) -> int:
            return len(self._metas) or 1

        def get(self, include=None):
            return {"metadatas": self._metas}

        def add(self, ids, embeddings, documents, metadatas):
            self.added.extend(ids)
            self._metas.extend(metadatas)

    fake = FakeCollection([{"source_id": "KB_OLD"}])

    retriever = chroma_client.VectorRetriever.__new__(chroma_client.VectorRetriever)
    retriever.directory = tmp_path
    retriever.collection = fake
    retriever._encode = lambda texts: [[0.0] * 4 for _ in texts]

    retriever._sync()

    assert any(meta.get("source_id") == "KB_TEST_NEW" for meta in fake._metas)
    assert fake.added, "新增资料没有写入 collection"


def test_vector_sync_skips_already_indexed_sources(tmp_path):
    """已经索引过的资料不重复写入，避免重启一次就翻一倍。"""
    from app.integrations import chroma_client

    doc = tmp_path / "old_source.md"
    doc.write_text(
        """---
source_id: KB_TEST_OLD
title: 已有资料
dimensions: [lifestyle]
---

## 一节

每天蔬菜不少于五百克。
""",
        encoding="utf-8",
    )

    class FakeCollection:
        def __init__(self):
            self._metas = [{"source_id": "KB_TEST_OLD"}]
            self.added: list[str] = []

        def count(self) -> int:
            return 1

        def get(self, include=None):
            return {"metadatas": self._metas}

        def add(self, ids, embeddings, documents, metadatas):
            self.added.extend(ids)

    fake = FakeCollection()
    retriever = chroma_client.VectorRetriever.__new__(chroma_client.VectorRetriever)
    retriever.directory = tmp_path
    retriever.collection = fake
    retriever._encode = lambda texts: [[0.0] * 4 for _ in texts]

    retriever._sync()
    assert fake.added == []
