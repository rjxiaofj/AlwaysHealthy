from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger
from app.tools.knowledge_base.retriever import Evidence, _parse_document

log = get_logger(__name__)


class VectorRetriever:
    """BGE-M3 + Chroma 检索通道。建索引与查询必须使用同一模型，模型变更时重建 collection。"""

    collection_name = "medical_knowledge"

    def __init__(self, directory: Path | None = None):
        settings = get_settings()
        import chromadb
        from sentence_transformers import SentenceTransformer

        self.directory = directory or Path(settings.knowledge_dir)
        self.model = SentenceTransformer(settings.bge_model_path)
        self.client = chromadb.PersistentClient(path=settings.chroma_dir)
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"}
        )
        self._sync()

    def _sync(self) -> None:
        """把磁盘上新增或改过的资料补进已有索引。

        只在 `count() == 0` 时整表建，会让后来加进 knowledge 的文件永远进不了
        向量库：容器重启时 collection 里已经有旧数据，判断直接跳过，
        新资料只有关键词那一路能召回，向量那一路完全看不到。
        这里按 source_id 比对，缺的补、有的跳过。
        """
        on_disk: dict[str, list[Evidence]] = {}
        for path in sorted(self.directory.glob("*.md")):
            for chunk in _parse_document(path):
                on_disk.setdefault(chunk.source_id, []).append(chunk)

        if not on_disk:
            return

        if self.collection.count() == 0:
            self._index()
            return

        indexed = {
            meta.get("source_id")
            for meta in (self.collection.get(include=["metadatas"]).get("metadatas") or [])
            if isinstance(meta, dict)
        }
        missing = [chunks for source_id, chunks in on_disk.items() if source_id not in indexed]
        if not missing:
            return
        flat = [chunk for chunks in missing for chunk in chunks]
        self._add(flat)
        log.info("chroma synced new sources=%s chunks=%s", len(missing), len(flat))

    def _encode(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(texts, normalize_embeddings=True).tolist()

    def _index(self) -> None:
        chunks: list[Evidence] = []
        for path in sorted(self.directory.glob("*.md")):
            chunks.extend(_parse_document(path))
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
                    score=round(1 - float(distance), 4),
                    population=meta.get("population") or "general",
                    condition=meta.get("condition") or "",
                )
            )
        return evidences
