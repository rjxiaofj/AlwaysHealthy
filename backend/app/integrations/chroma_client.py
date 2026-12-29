from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger
from app.integrations.bge_encoder import encode_texts, get_bge_model
from app.tools.knowledge_base.retriever import Evidence, _parse_document

log = get_logger(__name__)


class VectorRetriever:
    """BGE-M3 + Chroma 检索通道。建索引与查询必须使用同一模型，模型变更时重建 collection。"""

    collection_name = "medical_knowledge"

    def __init__(self, directory: Path | None = None):
        settings = get_settings()
        import chromadb

        self.directory = directory or Path(settings.knowledge_dir)
        self.model = get_bge_model()
        self.client = chromadb.PersistentClient(path=settings.chroma_dir)
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"}
        )
        self._sync()

    def _sync(self) -> None:
        """把磁盘上的有效资料同步进已有索引。

        只在 `count() == 0` 时整表建，会让后来加进 knowledge 的文件永远进不了
        向量库；只补新增不删旧，又会让停用/删除/改写的资料继续留在 collection 里。
        这里按 source_id 与 chunk 内容比对，缺的补、变的替换、不在磁盘有效集合里的删。
        """
        on_disk: dict[str, list[Evidence]] = {}
        for path in sorted(self.directory.glob("*.md")):
            try:
                chunks = _parse_document(path)
            except Exception as exc:
                log.warning("chroma skipped broken file=%s err=%s", path.name, exc)
                continue
            for chunk in chunks:
                on_disk.setdefault(chunk.source_id, []).append(chunk)

        if not on_disk:
            self._clear_collection()
            return

        if self.collection.count() == 0:
            self._add([chunk for chunks in on_disk.values() for chunk in chunks])
            log.info("chroma indexed chunks=%s", sum(len(items) for items in on_disk.values()))
            return

        raw = self.collection.get(include=["metadatas", "documents"])
        metadatas = list(raw.get("metadatas") or [])
        ids = list(raw.get("ids") or [])
        documents = list(raw.get("documents") or [])

        if not ids:
            indexed = {
                meta.get("source_id")
                for meta in metadatas
                if isinstance(meta, dict)
            }
            missing = [chunks for source_id, chunks in on_disk.items() if source_id not in indexed]
            if not missing:
                return
            flat = [chunk for chunks in missing for chunk in chunks]
            self._add(flat)
            log.info("chroma synced new sources=%s chunks=%s", len(missing), len(flat))
            return

        indexed_by_source: dict[str, dict[str, str | None]] = {}
        has_documents = len(documents) == len(ids)
        for index, meta in enumerate(metadatas):
            if index >= len(ids) or not isinstance(meta, dict):
                continue
            source_id = str(meta.get("source_id"))
            document = documents[index] if has_documents else None
            indexed_by_source.setdefault(source_id, {})[ids[index]] = document

        to_delete: list[str] = []
        for source_id, existing in indexed_by_source.items():
            if source_id not in on_disk:
                to_delete.extend(existing.keys())

        to_add: list[Evidence] = []
        for source_id, chunks in on_disk.items():
            desired = {chunk.chunk_id: chunk.content for chunk in chunks}
            existing = indexed_by_source.get(source_id)
            if existing is not None:
                if has_documents:
                    if existing == desired:
                        continue
                elif set(existing.keys()) == set(desired.keys()):
                    continue
            if existing:
                to_delete.extend(existing.keys())
            to_add.extend(chunks)

        unique_delete = list(dict.fromkeys(to_delete))
        if unique_delete:
            self._delete_ids(unique_delete)
        if to_add:
            self._add(to_add)
            log.info("chroma synced sources=%s chunks=%s", len(on_disk), len(to_add))

    def _delete_ids(self, ids: list[str]) -> None:
        if not ids:
            return
        try:
            self.collection.delete(ids=ids)
        except Exception as exc:  # chroma 删除失败不能把检索器拖崩
            log.warning("chroma delete stale chunks failed: %s", exc)

    def _clear_collection(self) -> None:
        """磁盘上没有有效资料时清空 collection，避免停用/删除后仍被检索到。"""
        if self.collection.count() == 0:
            return
        raw = self.collection.get(include=["metadatas"])
        ids = list(raw.get("ids") or [])
        if ids:
            self._delete_ids(ids)
            return
        client = getattr(self, "client", None)
        if client is None:
            return
        try:
            client.delete_collection(self.collection_name)
        except Exception as exc:
            log.info("chroma collection 无需删除: %s", exc)
        self.collection = client.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"}
        )

    def _encode(self, texts: list[str]) -> list[list[float]]:
        return encode_texts(texts)

    def _index(self) -> None:
        chunks: list[Evidence] = []
        for path in sorted(self.directory.glob("*.md")):
            try:
                chunks.extend(_parse_document(path))
            except Exception as exc:
                log.warning("chroma skipped broken file=%s err=%s", path.name, exc)
        if not chunks:
            return
        self._add(chunks)
        log.info("chroma indexed chunks=%s", len(chunks))

    def _add(self, chunks: list[Evidence]) -> None:
        """把一批 chunk 写进 collection。整表建与增量同步共用同一套元数据口径。"""
        self.collection.add(
            ids=[chunk.chunk_id for chunk in chunks],
            embeddings=self._encode([chunk.content for chunk in chunks]),
            documents=[chunk.content for chunk in chunks],
            metadatas=[
                {
                    "source_id": chunk.source_id,
                    "title": chunk.title,
                    "version": chunk.version,
                    "dimension": chunk.dimension,
                    "chapter": chunk.chapter,
                    # chroma 的元数据不收 None，页码用 0 表示没有页码
                    "page": chunk.page or 0,
                    "population": chunk.population,
                    "condition": chunk.condition,
                }
                for chunk in chunks
            ],
        )

    def refresh(self) -> None:
        """后台改过知识库文件后整表重建。

        只 add 不删，会让已删除资料的 chunk 继续参与检索；只按 source_id 删，
        又漏掉同一份资料里删掉的那几节。整表重来最省心，语料只有十几份。
        """
        try:
            self.client.delete_collection(self.collection_name)
        except Exception as exc:  # chroma 对不存在的 collection 抛的异常类型不稳定
            log.info("chroma collection 无需删除: %s", exc)
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"}
        )
        self._index()

    @property
    def size(self) -> int:
        return self.collection.count()

    async def search(self, query: str, dimension: str | None = None, top_k: int = 5) -> list[Evidence]:
        where: dict[str, Any] | None = None
        if dimension:
            where = {"dimension": {"$in": [dimension, "common"]}}
        try:
            result = self.collection.query(
                query_embeddings=self._encode([query]),
                n_results=top_k,
                where=where,
            )
        except Exception as exc:
            # 后台重建索引或另一个进程 refresh 过 collection 之后，本进程里持有的
            # 旧句柄会指向一个已经不存在的 collection。这不是查询写错了，而是句柄过期，
            # 重新取一次就能继续；不接住的话整条咨询链路会直接 500
            if "does not exist" not in str(exc).lower():
                raise
            log.warning("chroma collection 句柄失效，重新获取: %s", exc)
            self.collection = self.client.get_or_create_collection(
                name=self.collection_name, metadata={"hnsw:space": "cosine"}
            )
            if self.collection.count() == 0:
                self._index()
            result = self.collection.query(
                query_embeddings=self._encode([query]),
                n_results=top_k,
                where=where,
            )
        evidences: list[Evidence] = []
        for index, chunk_id in enumerate(result["ids"][0]):
            meta = result["metadatas"][0][index]
            distance = result["distances"][0][index] if result.get("distances") else 0.0
            # cosine 距离转相似度后过滤低相关长尾，避免无关主题凑进引用来源
            score = round(1 - float(distance), 4)
            if score < 0.45:
                continue
            evidences.append(
                Evidence(
                    source_id=meta["source_id"],
                    chunk_id=chunk_id,
                    title=meta["title"],
                    version=meta.get("version", ""),
                    page=meta.get("page") or None,
                    dimension=meta["dimension"],
                    chapter=meta.get("chapter", ""),
                    content=result["documents"][0][index],
                    score=score,
                    population=meta.get("population") or "general",
                    condition=meta.get("condition") or "",
                )
            )
        return evidences
