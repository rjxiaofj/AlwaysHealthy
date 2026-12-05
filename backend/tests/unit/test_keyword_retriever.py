"""关键词检索的分词与打分。

两个真实回归：
1. 「是不是」「都要」「什么」这类虚词二元组在几乎每篇文档都出现，命中它们不代表
   语义相关，曾把无关文档顶到前排。
2. 旧的「IDF / sqrt(文档长度)」打分对短文档系统性抬升，问「血压多少算高血压」时
   血脂文档排到了高血压前面。改用 BM25 后修正。
"""

import pytest

from app.tools.knowledge_base.retriever import KeywordRetriever, query_tokens, tokenize


def test_function_bigrams_dropped_from_query() -> None:
    tokens = query_tokens("补钙是不是都要吃钙片")
    assert "是不是" not in tokens
    assert "都要" not in tokens
    # 实词二元组必须保留，否则「补钙」这类关键词就丢了
    assert "补钙" in tokens
    assert "钙片" in tokens


def test_query_drops_pure_function_tokens() -> None:
    tokens = query_tokens("怎么了呢")
    assert all(len(t) > 1 for t in tokens)
    assert "怎么" not in tokens and "了" not in tokens


def test_meaningful_bigram_kept() -> None:
    # 「要吃」里有实词「吃」，不属于纯虚词二元组
    assert "要吃" in tokenize("要吃点什么")


def _make_retriever(tmp_path) -> KeywordRetriever:
    doc = """---
source_id: KB_TEST_WATER
title: 饮水
dimensions: [common]
target_condition: "全体人群"
---
## 饮水量
成年人每天建议饮水一千五百到一千七百毫升，优先白水。

## 运动补水
运动出汗后应及时补水，避免脱水。
"""
    (tmp_path / "water.md").write_text(doc, encoding="utf-8")
    return KeywordRetriever(tmp_path)


@pytest.mark.asyncio
async def test_relevant_chunk_ranks_first(tmp_path) -> None:
    retriever = _make_retriever(tmp_path)
    hits = await retriever.search("每天喝多少水", top_k=5)
    assert hits
    assert hits[0].source_id == "KB_TEST_WATER"


@pytest.mark.asyncio
async def test_no_match_returns_empty(tmp_path) -> None:
    retriever = _make_retriever(tmp_path)
    assert await retriever.search("股票怎么买", top_k=5) == []


def test_idf_non_negative(tmp_path) -> None:
    retriever = _make_retriever(tmp_path)
    # 词在全部文档都出现时 idf 应趋近 0，不能为负把分数拉低
    assert retriever._idf("饮水") >= 0.0