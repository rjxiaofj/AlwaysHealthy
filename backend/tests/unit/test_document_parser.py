import io
from pathlib import Path

from pypdf import PdfWriter

from app.services import document_parser


def codes(fields) -> dict[str, float]:
    return {item.metric_code: item.value for item in fields}


def test_bp_pair_line() -> None:
    result = codes(document_parser.parse_text("血压 138/88 mmHg"))
    assert result == {"systolic_bp": 138.0, "diastolic_bp": 88.0}


def test_bp_separate_lines() -> None:
    result = codes(document_parser.parse_text("收缩压：150\n舒张压：95"))
    assert result == {"systolic_bp": 150.0, "diastolic_bp": 95.0}


def test_bp_pair_wins_over_lonely_numbers() -> None:
    text = "本次血压 132/84，历史收缩压 150"
    result = codes(document_parser.parse_text(text))
    # 同一编码只取第一次命中，合并写法的值排在前
    assert result["systolic_bp"] == 132.0
    assert result["diastolic_bp"] == 84.0


def test_mgdl_converted_to_mmol() -> None:
    text = "空腹血糖 140 mg/dL  甘油三酯 204 mg/dL  低密度脂蛋白 158 mg/dL  高密度脂蛋白 42 mg/dL"
    result = codes(document_parser.parse_text(text))
    assert result["fasting_glucose"] == 7.78
    assert result["triglycerides"] == 2.3
    assert result["ldl_c"] == 4.09
    assert result["hdl_c"] == 1.09


def test_mmol_left_alone() -> None:
    result = codes(document_parser.parse_text("低密度脂蛋白 4.10 mmol/L"))
    assert result["ldl_c"] == 4.1


def test_out_of_range_dropped() -> None:
    result = document_parser.parse_text("心率 999  体重 3  腰围 500")
    assert result == []


def test_unknown_metric_ignored() -> None:
    # 总胆固醇不在指标表里，识别到也不出现在结果里，避免给出无法落库的字段
    result = document_parser.parse_text("总胆固醇 6.2 mmol/L")
    assert result == []


def test_empty_text() -> None:
    assert document_parser.parse_text("本报告仅供参考") == []


def test_image_is_unsupported(tmp_path: Path) -> None:
    path = tmp_path / "a.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    outcome = document_parser.parse_document(path, "image/png")
    assert outcome.status == "unsupported"
    assert outcome.fields == []
    assert "图片" in outcome.message


def test_pdf_without_text_layer(tmp_path: Path) -> None:
    path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    path.write_bytes(buffer.getvalue())

    outcome = document_parser.parse_document(path, "application/pdf")
    assert outcome.status == "unsupported"
    assert "文字层" in outcome.message


def test_broken_pdf_reports_failed(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\nthis is not a real pdf")
    outcome = document_parser.parse_document(path, "application/pdf")
    assert outcome.status == "failed"
    assert outcome.fields == []


# ---------------------------------------------------------------- 全格式识别


def _make_docx(path: Path, lines: list[str]) -> None:
    import docx

    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    document.save(str(path))


def _make_xlsx(path: Path, rows: list[list[str]]) -> None:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    workbook.save(str(path))


def test_docx_text_extracted(tmp_path: Path) -> None:
    path = tmp_path / "report.docx"
    _make_docx(path, ["体检报告", "血压 138/88 mmHg"])
    text = document_parser.read_text_content(path, "docx")
    assert "血压 138/88" in text


def test_xlsx_text_extracted(tmp_path: Path) -> None:
    path = tmp_path / "labs.xlsx"
    _make_xlsx(path, [["项目", "结果"], ["空腹血糖", "6.1 mmol/L"]])
    text = document_parser.read_text_content(path, "xlsx")
    assert "空腹血糖" in text


async def test_smart_parse_docx_falls_back_to_regex(tmp_path: Path) -> None:
    # 测试环境不配模型，structure_text 返回空，应回落到正则，仍能抽出指标
    path = tmp_path / "report.docx"
    _make_docx(path, ["本次血压 146/92 mmHg", "空腹血糖 6.4 mmol/L"])
    outcome = await document_parser.smart_parse(path, "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    codes = {item.metric_code for item in outcome.metric_fields}
    assert outcome.status == "parsed"
    assert "systolic_bp" in codes
    assert "fasting_glucose" in codes


async def test_smart_parse_image_without_vision_is_unsupported(tmp_path: Path) -> None:
    path = tmp_path / "a.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"fake")
    outcome = await document_parser.smart_parse(path, "png", "image/png")
    assert outcome.status == "unsupported"
    assert "多模态" in outcome.message


async def test_smart_parse_image_retries_with_fallback_prompt(tmp_path: Path, monkeypatch) -> None:
    class FakeVision:
        ready = True

        def __init__(self) -> None:
            self.calls = 0

        async def try_read_image(self, image_bytes: bytes, mime_type: str, prompt: str) -> str | None:
            self.calls += 1
            if self.calls == 1:
                return ""
            return "体检项目 收缩压 142 mmHg ↑"

    fake = FakeVision()
    monkeypatch.setattr(document_parser, "get_vision", lambda: fake)
    path = tmp_path / "blurry.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0fake")

    outcome = await document_parser.smart_parse(path, "jpg", "image/jpeg")
    assert fake.calls == 2
    assert outcome.status == "parsed"
    assert "收缩压 142" in outcome.raw_text


def test_report_analysis_filters_full_content_list() -> None:
    from app.services.report_analysis_service import _parse_analysis

    raw = (
        '{"summary":"血压偏高需复查","sections":['
        '{"heading":"报告完整内容清单","paragraphs":[],"items":["白细胞 6.0"]},'
        '{"heading":"重点关注与异常提醒","paragraphs":[],"items":["收缩压 148 mmHg 偏高"]}'
        ']}'
    )
    parsed = _parse_analysis(raw)
    assert parsed["summary"] == "血压偏高需复查"
    assert [s["heading"] for s in parsed["sections"]] == ["重点关注与异常提醒"]
