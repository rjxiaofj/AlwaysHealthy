"""混合检索的融合逻辑。

向量与关键词两路的失败场景互补：向量抓语义但可能漏掉精确术语，关键词抓术语
但对换个说法不敏感。融合用 RRF，只看各路名次不看绝对分数。这里用假检索器把
融合规则钉住，不依赖真实模型。
"""

import pytest

from app.tools.knowledge_base.retriever import Evidence, HybridRetriever


def _ev(chunk_id: str, source: str = "KB_X") -> Evidence:
    return Evidence(
        source_id=source,
        chunk_id=chunk_id,
        title="t",
        version="2024",
        page=None,
        dimension="common",
        chapter="c",
        content=f"content {chunk_id}",
    )


class _FakeRetriever:
    def __init__(self, hits):
        self._hits = hits

    async def search(self, query, dimension=None, top_k=5):
        return list(self._hits)[:top_k]


def _hybrid(vector_hits, keyword_hits) -> HybridRetriever:
    hybrid = HybridRetriever.__new__(HybridRetriever)
    hybrid.rrf_k = 60
    hybrid.vector = _FakeRetriever(vector_hits)
    hybrid.keyword = _FakeRetriever(keyword_hits)
    return hybrid


@pytest.mark.asyncio
async def test_agreed_chunk_ranks_first() -> None:
    """两路都排第一的片段，融合后必须仍排第一。"""
    hybrid = _hybrid([_ev("a"), _ev("b")], [_ev("a"), _ev("c")])
    results = await hybrid.search("q", top_k=3)
    assert results[0].chunk_id == "a"


@pytest.mark.asyncio
async def test_only_vector_hit_still_included() -> None:
    """只在向量路出现的片段不能因为关键词路没命中就丢掉。"""
    hybrid = _hybrid([_ev("v1")], [_ev("k1")])
    ids = {item.chunk_id for item in await hybrid.search("q", top_k=5)}
    assert ids == {"v1", "k1"}


@pytest.mark.asyncio
async def test_results_respect_top_k() -> None:
    hybrid = _hybrid([_ev("a"), _ev("b")], [_ev("c"), _ev("d")])
    assert len(await hybrid.search("q", top_k=2)) == 2


@pytest.mark.asyncio
async def test_duplicate_across_channels_merged() -> None:
    """同一条片段被两路都召回时只能出现一次，分数叠加而不是重复两条。"""
    hybrid = _hybrid([_ev("same")], [_ev("same")])
    results = await hybrid.search("q", top_k=5)
    assert [item.chunk_id for item in results] == ["same"]


@pytest.mark.asyncio
async def test_empty_both_channels() -> None:
    hybrid = _hybrid([], [])
    assert await hybrid.search("q", top_k=5) == []