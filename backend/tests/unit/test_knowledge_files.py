"""知识库文件的格式契约。

后台能在线增删资料，模型也会被要求产出新资料，所以这些字段不是「写着好看」：
缺 source_id 不能入库，维度写错会让检索通道筛不到，source_id 重复会让台账互相覆盖。
这里把规则钉在测试里，新加资料时先跑一遍，比等运行时抛错早得多。

早期那批资料是手写的，`original_url` 普遍是 null，片段也常只有一两段。
契约只校验「会不会让系统出错」，来源 URL 完整属于内容质量问题，另行对待。
"""

import re
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.tools.knowledge_base.retriever import _parse_document, load_document

DIMENSIONS = {"cardiovascular", "metabolic", "sleep", "mental", "lifestyle", "common"}
SOURCE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,63}$")


def knowledge_files() -> list[Path]:
    return sorted(Path(get_settings().knowledge_dir).glob("*.md"))


def test_has_knowledge_files() -> None:
    assert knowledge_files(), "知识库目录里一份资料都没有"


@pytest.mark.parametrize("path", knowledge_files(), ids=lambda p: p.name)
def test_metadata_is_valid(path: Path) -> None:
    meta, _ = load_document(path)
    source_id = meta["source_id"]
    assert SOURCE_ID.match(source_id), f"{path.name} 的 source_id 不合规: {source_id}"
    assert meta.get("title"), f"{path.name} 缺 title"
    assert meta.get("issuing_org"), f"{path.name} 缺 issuing_org"
    dimensions = meta.get("dimensions") or []
    assert dimensions, f"{path.name} 缺 dimensions"
    assert set(dimensions) <= DIMENSIONS, f"{path.name} 有未知维度: {set(dimensions) - DIMENSIONS}"
    url = meta.get("original_url")
    assert url is None or str(url).startswith("http"), f"{path.name} 的 original_url 既不是空也不是链接: {url}"
    assert str(meta.get("effective_status", "active")) in ("active", "archived")


@pytest.mark.parametrize("path", knowledge_files(), ids=lambda p: p.name)
def test_body_produces_at_least_one_chunk(path: Path) -> None:
    """每份在用资料至少要切出一个片段，切不出来等于入库了却检索不到。"""
    meta, _ = load_document(path)
    if str(meta.get("effective_status", "active")) == "archived":
        return
    assert _parse_document(path), f"{path.name} 一个片段也切不出来，正文或分节有问题"


def test_source_ids_are_unique() -> None:
    seen: dict[str, str] = {}
    for path in knowledge_files():
        source_id = load_document(path)[0]["source_id"]
        assert source_id not in seen, f"{path.name} 与 {seen[source_id]} 的 source_id 重复: {source_id}"
        seen[source_id] = path.name


def test_chunk_ids_are_unique() -> None:
    """chunk_id 是向量库的主键，重复会让后写入的片段直接覆盖前一条。"""
    seen: set[str] = set()
    for path in knowledge_files():
        for chunk in _parse_document(path):
            assert chunk.chunk_id not in seen, f"chunk_id 重复: {chunk.chunk_id}"
            seen.add(chunk.chunk_id)


def test_no_chunk_content_is_left_unparsed() -> None:
    """停用资料不进索引，其余资料都必须能在检索结果里出现。"""
    ids = {chunk.source_id for path in knowledge_files() for chunk in _parse_document(path)}
    for path in knowledge_files():
        meta, _ = load_document(path)
        source_id = meta["source_id"]
        if str(meta.get("effective_status", "active")) == "archived":
            assert source_id not in ids, f"{path.name} 已停用却仍在索引里"
        else:
            assert source_id in ids, f"{path.name} 没有进入索引"