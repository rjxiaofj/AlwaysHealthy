"""关键词检索的分词与打分。

两个真实回归：
1. 「是不是」「都要」「什么」这类虚词二元组在几乎每篇文档都出现，命中它们不代表
   语义相关，曾把无关文档顶到前排。
2. 旧的「IDF / sqrt(文档长度)」打分对短文档系统性抬升，问「血压多少算高血压」时
   血脂文档排到了高血压前面。改用 BM25 后修正。
"""

import pytest

from app.tools.knowledge_base.retriever import KeywordRetriever, expand_query, query_tokens, tokenize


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


def test_expand_query_does_not_treat_lipoprotein_as_protein() -> None:
    """「低密度脂蛋白」含「蛋白」二字，不能触发增肌蛋白质扩展把血脂问题带偏。"""
    expanded = expand_query("体检血脂轻度异常，低密度脂蛋白偏高，平时怎么吃？")
    assert "每日蛋白质总量" not in expanded
    assert "增肌" not in expanded


def test_expand_query_ignores_negated_diabetes_history() -> None:
    """「没有糖尿病史」是排除病种，不能触发糖尿病膳食扩展压过低血糖识别片段。"""
    expanded = expand_query("我没有糖尿病史，最近心慌手抖出冷汗是怎么回事？")
    assert "膳食管理" not in expanded
    assert "低血糖生成指数" not in expanded


def test_expand_query_adds_gout_and_salt_quantity_terms() -> None:
    gout = expand_query("痛风发作时饮食上要注意什么？")
    assert "高尿酸血症" in gout
    assert "限制饮酒" in gout
    salt = expand_query("高血压患者每天能吃多少盐？")
    assert "推荐量" in salt
    assert "5克" in salt


def test_idf_non_negative(tmp_path) -> None:
    retriever = _make_retriever(tmp_path)
    # 词在全部文档都出现时 idf 应趋近 0，不能为负把分数拉低
    assert retriever._idf("饮水") >= 0.0