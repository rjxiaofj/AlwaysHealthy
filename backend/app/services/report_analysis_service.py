"""报告记录的 AI 分析。

流程与上传彻底分开：
1. 上传只落盘，`parse_status='pending'`；
2. 用户点「AI 识别」，每份文件解析结果写进 `file_assets.parsed_payload`（`file_service.parse_file`）；
3. 用户点「生成分析」，把这份记录下**所有已识别文件**的字段汇总后交给模型，结果写进
   `report_records.ai_analysis` 并留时间戳。分析结果不重算，重算要用户显式点。

为什么分析要单独一步而不是上传时顺手做：一份 PDF 解析三十秒，模型再分析十几秒。
串成一个请求，用户等一分钟还会以为文件没传上去。分开之后每步都有明确结果可看。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import Conflict, NotFound
from app.core.logging import get_logger
from app.db.models import FileAsset, ReportRecord
from app.integrations.llm_client import get_llm
from app.repositories import chat as chat_repo

log = get_logger(__name__)

# 分析提示词。约束和评估链路一致：不给诊断、不写剂量、异常提示就医；只输出精炼摘要与重点注意事项，不罗列完整清单
_SYSTEM = (
    "你是一名健康信息整理助手。用户上传了体检或检查资料，系统已通过视觉/文档识别提取出"
    "结构化指标、档案字段以及报告原文。请提炼一份重点突出、简洁易读的中文综合摘要，要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"summary\":\"1-2句核心结论摘要\",\"sections\":[{\"heading\":\"小节标题\",\"paragraphs\":[\"段落\"],\"items\":[\"条目\"]}]}。\n"
    "2. 不要输出「报告完整内容清单」，不要把所有正常项目逐条抄录；只聚焦提炼重要摘要、偏高/偏低或异常提示项以及需要注意的事项。\n"
    "3. 只依据给出的数据与原文，不要推测没提供的数值，不要编造参考范围；如果部分资料信息较少或存在模糊片段，也要尽量把已识别出的有用信息提炼出来。\n"
    "4. 不得给出确诊、处方、用药剂量、停药或换药建议。指标偏高/偏低或有异常描述时提示「建议携原件就医，由医生结合临床判断」，不要自己下结论。\n"
    "5. sections 控制在 2-3 个高价值小节，建议包含：重点关注与异常提醒、核心健康摘要、日常注意与复查建议。每条简洁明了，方便快速阅读。"
)

_INSTRUCTION = "以下是这份记录下所有已识别文件汇总出的数据：\n"


def _collect_fields(
    files: list[FileAsset],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]], list[str]]:
    """把多份文件的解析结果合并（含结构化指标、档案字段与完整识别原文）。"""
    metrics: list[dict[str, Any]] = []
    profile: list[dict[str, Any]] = []
    raw_texts: list[dict[str, str]] = []
    seen_metric: set[str] = set()
    seen_profile: set[str] = set()
    pending: list[str] = []
    for asset in files:
        payload = asset.parsed_payload or {}
        if asset.parse_status == "pending":
            pending.append(asset.original_filename)
            continue
        raw_text = str(payload.get("raw_text") or "").strip()
        if raw_text:
            raw_texts.append({"source": asset.original_filename, "text": raw_text[:8000]})
        for item in payload.get("fields") or []:
            code = item.get("metric_code")
            if not code or code in seen_metric:
                continue
            seen_metric.add(code)
            metrics.append(
                {
                    "metric_code": code,
                    "value": item.get("value"),
                    "raw": item.get("raw", ""),
                    "source": asset.original_filename,
                }
            )
        for item in payload.get("profile_fields") or []:
            key = item.get("field_key")
            if not key or key in seen_profile:
                continue
            seen_profile.add(key)
            profile.append(
                {
                    "field_key": key,
                    "value": item.get("value"),
                    "raw": item.get("raw", ""),
                    "source": asset.original_filename,
                }
            )
    return metrics, profile, raw_texts, pending


def _user_prompt(
    record: ReportRecord,
    metrics: list[dict[str, Any]],
    profile: list[dict[str, Any]],
    raw_texts: list[dict[str, str]],
) -> str:
    parts = [f"记录标题：{record.title}"]
    if record.record_date:
        parts.append(f"资料日期：{record.record_date.isoformat()}")
    if record.note:
        parts.append(f"用户备注：{record.note}")
    parts.append(f"结构化指标（{len(metrics)} 项）：{json.dumps(metrics, ensure_ascii=False)}")
    parts.append(f"档案字段（{len(profile)} 项）：{json.dumps(profile, ensure_ascii=False)}")
    if raw_texts:
        parts.append("各份报告完整识别原文如下：")
        for doc in raw_texts:
            parts.append(f"【{doc['source']}】\n{doc['text']}")
    elif not metrics and not profile:
        parts.append("注意：这份记录的文件里没有提取到可用的文字、数值指标或档案字段。")
    return _INSTRUCTION + "\n".join(parts)


def _parse_analysis(raw: str) -> dict[str, Any]:
    """解析模型返回。结构不对就退化成整段文本，不把畸形 JSON 丢给前端。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"summary": raw.strip()[:200], "sections": [], "raw": raw}
    summary = str(data.get("summary") or "").strip()
    sections = []
    for item in data.get("sections") or []:
        if not isinstance(item, dict):
            continue
        heading = str(item.get("heading") or "").strip()
        # 过滤冗长的「报告完整内容清单」小节，前端只呈现核心摘要与注意事项
        if "完整内容清单" in heading:
            continue
        sections.append(
            {
                "heading": heading,
                "paragraphs": [str(p) for p in (item.get("paragraphs") or []) if str(p).strip()],
                "items": [str(p) for p in (item.get("items") or []) if str(p).strip()],
            }
        )
    return {"summary": summary, "sections": sections}


async def analyze(session: AsyncSession, user_id: UUID, record_id: UUID) -> dict[str, Any]:
    """对一条报告记录生成 AI 分析，结果落库。

    先检查有没有已识别的文件：一份都没有时直接拒绝，让用户先去点「AI 识别」，
    而不是拿空数据跑一次模型、产出一段「资料不足」的废话。
    """
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")
    files = await chat_repo.files_of(session, user_id, report_record_id=record_id)
    if not files:
        raise Conflict("这条记录还没有文件，先上传资料")

    metrics, profile, raw_texts, pending = _collect_fields(files)
    if pending and not metrics and not profile and not raw_texts:
        raise Conflict("还有文件没有识别，先点「AI 识别」再生成分析")

    llm = get_llm()
    if not llm.ready:
        raise Conflict("当前未配置 AI 模型，无法生成分析")

    try:
        raw = await asyncio.wait_for(
            llm.complete(_SYSTEM, _user_prompt(record, metrics, profile, raw_texts), temperature=0.2, agent="report"),
            timeout=90,
        )
    except asyncio.TimeoutError as exc:
        raise Conflict("分析超时，稍后重试") from exc

    analysis = _parse_analysis(raw)
    analysis["source_files"] = [str(asset.id) for asset in files]
    analysis["source_file_names"] = [asset.original_filename for asset in files]
    analysis["metric_count"] = len(metrics)
    analysis["profile_field_count"] = len(profile)
    analysis["pending_files"] = pending
    analysis["model"] = llm.model
    analysis["generated_at"] = datetime.now(timezone.utc).isoformat()

    record.ai_analysis = analysis
    record.ai_analyzed_at = datetime.now(timezone.utc)
    await session.commit()
    return analysis


async def clear_analysis(session: AsyncSession, user_id: UUID, record_id: UUID) -> None:
    """把分析结果清掉，下次生成重新跑。文件与识别结果不动。"""
    record = await chat_repo.record_of(session, user_id, record_id)
    if record is None:
        raise NotFound("报告记录不存在")
    record.ai_analysis = None
    record.ai_analyzed_at = None
    await session.commit()
