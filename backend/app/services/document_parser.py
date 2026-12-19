import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pypdf import PdfReader

from app.core.logging import get_logger
from app.integrations.vision_client import get_vision
from app.tools.metrics import METRIC_DEFS, PROFILE_FIELD_DEFS

log = get_logger(__name__)

# 演示环境够用，超大报告不做分片解析
MAX_PAGES = 30
MAX_TEXT_CHARS = 200_000

# 报告里的血脂血糖常用 mg/dL，换算成 METRIC_DEFS 约定的单位需要除以这个系数
UNIT_DIVISORS = {
    "fasting_glucose": 18.0,
    "ldl_c": 38.67,
    "hdl_c": 38.67,
    "triglycerides": 88.57,
}

UNIT_WINDOW = 16


@dataclass(frozen=True)
class Rule:
    metric_code: str
    patterns: tuple[str, ...]


# 只认常见检验单写法。数值后面必须能落到取值区间，否则当作误匹配丢掉
RULES: tuple[Rule, ...] = (
    Rule("systolic_bp", (r"收缩压\D{0,6}(\d{2,3})",)),
    Rule("diastolic_bp", (r"舒张压\D{0,6}(\d{2,3})",)),
    Rule("heart_rate", (r"(?:静息)?心率\D{0,6}(\d{2,3})",)),
    Rule("weight_kg", (r"体重\D{0,6}(\d{2,3}(?:\.\d)?)",)),
    Rule("waist_cm", (r"腰围\D{0,6}(\d{2,3}(?:\.\d)?)",)),
    Rule("fasting_glucose", (r"空腹血糖\D{0,6}(\d{1,3}(?:\.\d{1,2})?)", r"血糖\D{0,6}(\d{1,3}(?:\.\d{1,2})?)")),
    Rule("hba1c", (r"糖化血红蛋白\D{0,6}(\d{1,2}(?:\.\d{1,2})?)",)),
    Rule("ldl_c", (r"低密度脂蛋白\D{0,6}(\d{1,3}(?:\.\d{1,2})?)",)),
    Rule("hdl_c", (r"高密度脂蛋白\D{0,6}(\d{1,3}(?:\.\d{1,2})?)",)),
    Rule("triglycerides", (r"甘油三酯\D{0,6}(\d{1,3}(?:\.\d{1,2})?)",)),
)

# 血压常写成一行两个数，单独认一次
BLOOD_PRESSURE_PAIR = r"血压\D{0,6}(\d{2,3})\s*/\s*(\d{2,3})"


@dataclass(frozen=True)
class ExtractedField:
    metric_code: str
    value: float
    raw: str


@dataclass
class ParseOutcome:
    status: str
    fields: list[ExtractedField]
    message: str


@dataclass
class ExtractedProfileField:
    field_key: str
    value: str
    raw: str


@dataclass
class SmartParseOutcome:
    status: str
    metric_fields: list[ExtractedField] = field(default_factory=list)
    profile_fields: list[ExtractedProfileField] = field(default_factory=list)
    message: str = ""
    raw_text: str = ""


# 文本类（可直读文字层）与图片类（需要多模态识别）分组，准入时按组分别拿签名校验
TEXT_SUFFIXES = {"pdf", "docx", "xlsx", "pptx"}
IMAGE_SUFFIXES = {"jpg", "jpeg", "png", "webp"}


def _to_float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _normalize(code: str, value: float, window: str) -> float | None:
    # 血糖血脂按 mg/dL 记时数值会大一个量级，靠命中位置后面的单位判断
    if "mg/dl" in window.lower() and code in UNIT_DIVISORS:
        return value / UNIT_DIVISORS[code]
    return value


def _in_range(code: str, value: float) -> bool:
    definition = METRIC_DEFS.get(code)
    if definition is None:
        return False
    return definition.low <= value <= definition.high


def _accept(
    code: str,
    value: float,
    raw: str,
    position: int,
    found: dict[str, tuple[int, "ExtractedField"]],
) -> None:
    if not _in_range(code, value):
        return
    # 体检单靠前的是本次结果，后面的多为历史对比列，同编码取位置最靠前的一条
    current = found.get(code)
    if current is not None and current[0] <= position:
        return
    found[code] = (position, ExtractedField(metric_code=code, value=round(value, 2), raw=raw.strip()))


def parse_text(text: str) -> list[ExtractedField]:
    """从纯文本里抽候选指标。同一编码按原文位置取第一条，其余由用户核对原文后决定。"""
    found: dict[str, tuple[int, ExtractedField]] = {}

    for rule in RULES:
        for pattern in rule.patterns:
            match = re.search(pattern, text)
            if match is None:
                continue
            value = _to_float(match.group(1))
            if value is None:
                continue
            window = text[match.end() : match.end() + UNIT_WINDOW]
            value = _normalize(rule.metric_code, value, window)
            if value is not None:
                _accept(rule.metric_code, value, match.group(0), match.start(), found)
            break

    pair = re.search(BLOOD_PRESSURE_PAIR, text)
    if pair is not None:
        systolic = _to_float(pair.group(1))
        diastolic = _to_float(pair.group(2))
        if systolic is not None:
            _accept("systolic_bp", systolic, pair.group(0), pair.start(), found)
        if diastolic is not None:
            _accept("diastolic_bp", diastolic, pair.group(0), pair.start(), found)

    ordered = sorted(found.values(), key=lambda item: item[0])
    return [field for _, field in ordered]


def extract_pdf_text(path: Path) -> tuple[str, int]:
    reader = PdfReader(str(path))
    pages = reader.pages[:MAX_PAGES]
    chunks: list[str] = []
    for page in pages:
        chunks.append(page.extract_text() or "")
        if sum(len(chunk) for chunk in chunks) > MAX_TEXT_CHARS:
            break
    return "\n".join(chunks), len(reader.pages)


def _extract_docx_text(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text for cell in row.cells))
    return "\n".join(parts)


def _extract_xlsx_text(path: Path) -> str:
    import openpyxl

    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts: list[str] = []
    try:
        for sheet in workbook.worksheets:
            parts.append(f"# {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                cells = [str(value) for value in row if value is not None and str(value).strip()]
                if cells:
                    parts.append("\t".join(cells))
    finally:
        workbook.close()
    return "\n".join(parts)


def _extract_pptx_text(path: Path) -> str:
    """按页读文本框与表格。图片型 PPT 没有文字层，由调用方落到 unsupported。"""
    from pptx import Presentation

    presentation = Presentation(str(path))
    parts: list[str] = []
    for index, slide in enumerate(presentation.slides, start=1):
        parts.append(f"# 第 {index} 页")
        for shape in slide.shapes:
            if shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    parts.append(text)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                    if cells:
                        parts.append("\t".join(cells))
    return "\n".join(parts)


def read_text_content(path: Path, suffix: str) -> str:
    """文本类附件抽取纯文字。docx/xlsx/pptx/pdf 分别处理，异常交给调用方判定 failed。"""
    if suffix == "pdf":
        text, _ = extract_pdf_text(path)
        return text
    if suffix == "docx":
        return _extract_docx_text(path)
    if suffix == "xlsx":
        return _extract_xlsx_text(path)
    if suffix == "pptx":
        return _extract_pptx_text(path)
    return ""


def _render_pdf_pages(path: Path, max_pages: int = 3) -> list[bytes]:
    """把扫描型 PDF 前若干页渲染成 PNG，给多模态模型识别。没有 PyMuPDF 或渲染失败返回空列表。"""
    try:
        import fitz  # PyMuPDF

        document = fitz.open(str(path))
        try:
            count = min(document.page_count, max_pages)
            pages: list[bytes] = []
            for idx in range(count):
                pixmap = document.load_page(idx).get_pixmap(dpi=150)
                pages.append(pixmap.tobytes("png"))
            return pages
        finally:
            document.close()
    except Exception as exc:  # noqa: BLE001  渲染失败不能影响上传，交给上层降级
        log.warning("pdf render failed path=%s err=%s", path.name, exc)
        return []


def _render_pdf_first_page(path: Path) -> bytes | None:
    """兼容旧调用：返回首页 PNG。"""
    pages = _render_pdf_pages(path, max_pages=1)
    return pages[0] if pages else None


# ---------------------------------------------------------------- 模型结构化

STRUCTURE_SYSTEM = (
    "你是体检报告信息抽取助手。只从用户提供的文字里抽取明确的健康指标与基础档案字段，"
    "不要推测、不要补造。只返回 JSON，不要解释。"
)

STRUCTURE_INSTRUCTION = (
    "从下面文字里抽取健康数据，返回 JSON 对象，格式：\n"
    '{"metrics":[{"code":"指标编码","value":数值,"raw":"原文片段"}],'
    '"profile":[{"key":"字段键","value":"字段值","raw":"原文片段"}]}\n'
    "指标编码只能从这些里选：" + "、".join(METRIC_DEFS.keys()) + "\n"
    "档案字段键只能从这些里选：" + "、".join(PROFILE_FIELD_DEFS.keys()) + "\n"
    "规则：数值型必须给数字。单位统一到：血压 mmHg、心率 bpm、体重 kg、腰围 cm、"
    "血糖血脂 mmol/L、糖化血红蛋白 %、睡眠 h。原文用 mg/dL 的血糖血脂请换算成 mmol/L。"
    "sex 取值只能是 male 或 female，birth_date 只能是 YYYY-MM-DD。"
    "没把握的字段不要输出。文字如下：\n"
)


def _parse_model_json(text: str) -> dict:
    import json

    cleaned = text.strip()
    # 模型偶尔会包 markdown 代码块
    cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
    cleaned = re.sub(r"```$", "", cleaned).strip()
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _sanitize_metric(item: dict) -> ExtractedField | None:
    code = str(item.get("code", "")).strip()
    definition = METRIC_DEFS.get(code)
    if definition is None:
        return None
    value = item.get("value")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not (definition.low <= number <= definition.high):
        return None
    return ExtractedField(metric_code=code, value=round(number, 2), raw=str(item.get("raw", "")).strip()[:120])


def _sanitize_profile(item: dict) -> ExtractedProfileField | None:
    key = str(item.get("key", "")).strip()
    if key not in PROFILE_FIELD_DEFS:
        return None
    raw_value = item.get("value")
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if not text:
        return None

    label, _unit, low, high = PROFILE_FIELD_DEFS[key]
    if key == "sex":
        lowered = text.lower()
        if lowered not in {"male", "female"}:
            return None
        text = lowered
    elif key == "birth_date":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return None
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            return None
        if parsed > date.today() or parsed < date(1900, 1, 1):
            return None
    elif key == "occupation":
        text = text[:64]
    elif low is not None and high is not None:
        try:
            number = float(text)
        except ValueError:
            return None
        if not (low <= number <= high):
            return None
        text = str(number)
    return ExtractedProfileField(field_key=key, value=text, raw=str(item.get("raw", "")).strip()[:120])


def structure_text_sync(text: str) -> tuple[list[ExtractedField], list[ExtractedProfileField]]:
    """保留的同步包装，仅给测试或脚本用。生产链路走 async 的 structure_text。"""
    import asyncio

    return asyncio.run(structure_text(text))


async def structure_text(text: str) -> tuple[list[ExtractedField], list[ExtractedProfileField]]:
    """把文字交给 LLM 抽成结构化字段。模型不可用或没抽到返回空，调用方回落到正则。"""
    from app.integrations.llm_client import get_llm

    llm = get_llm()
    if not llm.ready:
        return [], []
    snippet = text[:8000]
    payload = await llm.try_complete(STRUCTURE_SYSTEM, STRUCTURE_INSTRUCTION + snippet, temperature=0, agent="data_collector")
    if not payload:
        return [], []
    data = _parse_model_json(payload)

    metrics: list[ExtractedField] = []
    seen: set[str] = set()
    raw_metrics = data.get("metrics") if isinstance(data.get("metrics"), list) else []
    for item in raw_metrics:
        sanitized = _sanitize_metric(item) if isinstance(item, dict) else None
        if sanitized and sanitized.metric_code not in seen:
            metrics.append(sanitized)
            seen.add(sanitized.metric_code)

    profiles: list[ExtractedProfileField] = []
    seen_profile: set[str] = set()
    raw_profile = data.get("profile") if isinstance(data.get("profile"), list) else []
    for item in raw_profile:
        sanitized = _sanitize_profile(item) if isinstance(item, dict) else None
        if sanitized and sanitized.field_key not in seen_profile:
            profiles.append(sanitized)
            seen_profile.add(sanitized.field_key)

    return metrics, profiles


# ---------------------------------------------------------------- 统一入口


def parse_document(path: Path, mime_type: str) -> ParseOutcome:
    """老的同步入口，保留给单元测试与 PDF 正则路径。新流程走 smart_parse。"""
    if mime_type != "application/pdf":
        # 没有 OCR 能力，图片只保存不解析，不假装读过
        return ParseOutcome("unsupported", [], "图片资料暂不支持文字识别，仅保存原件")

    try:
        text, page_count = extract_pdf_text(path)
    except Exception as exc:
        log.warning("pdf extract failed path=%s err=%s", path.name, exc)
        return ParseOutcome("failed", [], "文件无法解析，可能已损坏或加密")

    if not text.strip():
        return ParseOutcome("unsupported", [], "没有可读取的文字层，可能是扫描件")

    fields = parse_text(text)
    if not fields:
        return ParseOutcome("parsed", [], f"读取 {page_count} 页，未发现可识别的指标")

    return ParseOutcome("parsed", fields, f"读取 {page_count} 页，识别出 {len(fields)} 项指标")


async def smart_parse(path: Path, suffix: str, mime_type: str) -> SmartParseOutcome:
    """全格式识别主入口：文本类直读文字层，图片/扫描件走多模态模型，再用 LLM 结构化。

    任何一步模型不可用都不报错，回落到正则或「只保存」，把状态如实写进结果。
    """
    text = ""
    vision_text = ""
    vision_unavailable = False
    pdf_without_text = False

    if suffix in TEXT_SUFFIXES:
        try:
            text = read_text_content(path, suffix)
        except Exception as exc:
            log.warning("text extract failed path=%s suffix=%s err=%s", path.name, suffix, exc)
            return SmartParseOutcome("failed", message="文件无法解析，可能已损坏或加密")

        if suffix == "pdf" and not text.strip():
            # 没有文字层，按扫描件处理，渲染前 3 页依次交给多模态模型
            pdf_without_text = True
            page_images = _render_pdf_pages(path, max_pages=3)
            page_texts: list[str] = []
            for page_idx, image_bytes in enumerate(page_images, start=1):
                page_text, unavailable = await _read_via_vision(image_bytes, "image/png")
                if unavailable:
                    vision_unavailable = True
                    break
                if page_text.strip():
                    page_texts.append(f"# 第 {page_idx} 页\n{page_text.strip()}")
            vision_text = "\n\n".join(page_texts)
    elif suffix in IMAGE_SUFFIXES:
        try:
            image_bytes = path.read_bytes()
        except OSError as exc:
            log.warning("image read failed path=%s err=%s", path.name, exc)
            return SmartParseOutcome("failed", message="文件无法读取")
        vision_text, vision_unavailable = await _read_via_vision(image_bytes, mime_type)

    combined = "\n".join(part for part in (text, vision_text) if part and part.strip()).strip()
    if not combined:
        if pdf_without_text:
            suffix_msg = "，且未配置多模态模型" if vision_unavailable else ""
            return SmartParseOutcome("unsupported", message=f"没有可读取的文字层，可能是扫描件{suffix_msg}，仅保存原件")
        if vision_unavailable:
            return SmartParseOutcome("unsupported", message="图片识别需要多模态模型，当前未配置，仅保存原件")
        return SmartParseOutcome("unsupported", message="没有可读取的文字，可能是空白或纯图片扫描件")

    # 先用模型结构化，抽不到再回落到正则（正则只覆盖常见检验单写法）
    metrics, profiles = await structure_text(combined)
    if not metrics:
        metrics = parse_text(combined)

    raw_snippet = combined[:12000]
    if not metrics and not profiles:
        return SmartParseOutcome(
            "parsed",
            message="已读取报告原文内容",
            raw_text=raw_snippet,
        )

    message = f"识别出 {len(metrics)} 项指标"
    if profiles:
        message += f"、{len(profiles)} 项档案字段"
    return SmartParseOutcome(
        "parsed",
        metric_fields=metrics,
        profile_fields=profiles,
        message=message,
        raw_text=raw_snippet,
    )


async def _read_via_vision(image_bytes: bytes, mime_type: str) -> tuple[str, bool]:
    """多模态识别。返回 (识别文字, 是否因未配置而降级)。

    尽量完整转写所有可见项目、数值、单位、参考范围、异常标记与检查结论；
    遇到模糊、倾斜或图表类图片首次返回空时，用关键信息提取提示词兜底重试一次，严禁编造。
    """
    vision = get_vision()
    if not vision.ready:
        return "", True
    primary_prompt = (
        "请完整提取这张体检报告或健康资料图片中的所有可见信息，按行整理输出："
        "包括检查项目名称、数值、单位、参考范围、高低/异常标记（如 ↑ ↓ H L 阳性 异常）、"
        "影像/检查所见、结论或印象、检查日期与基本信息。"
        "如果图片局部模糊、倾斜或包含图表，请尽量提取所有能够辨认的文字与数值，看不清的部分标注[模糊]或跳过，"
        "严禁编造未出现的数值。只输出提取内容，不要总结、不要解释。"
    )
    result = await vision.try_read_image(image_bytes, mime_type, primary_prompt)
    if result and result.strip():
        return result.strip(), False

    fallback_prompt = (
        "这张健康相关图片可能较模糊、倾斜或以图表/影像为主。"
        "请尽量从中提取任何可辨认的有用信息，例如检查类型、标题、日期、可见数值与单位、异常提示或结论短语；"
        "完全无法辨认的部分跳过，严禁猜测或编造。只输出提取到的信息。"
    )
    fallback = await vision.try_read_image(image_bytes, mime_type, fallback_prompt)
    if fallback and fallback.strip():
        return fallback.strip(), False
    return "", False
