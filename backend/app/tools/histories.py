"""既往史编码表与展示名解析。

放在 tools 下而不是服务层，是因为两个方向都要用它：服务层落库与展示、
采集层从对话里认病名。若放在服务层，采集层就得 import 服务层，代理侧反过来
依赖服务侧，链路会绕。这里只放纯数据与纯函数，不碰库。

编码口径说明：
- chd / stroke / cvd 三个编码被规则引擎的 cvd_history 直接消费，改了等于改风险
  判定口径，只许加不许改。
- 其余编码只作为档案记录与计划生成的参考，不参与规则引擎的编码判断。
"""

from typing import Any

HISTORY_CODES: dict[str, str] = {
    # 已有六项
    "hypertension": "高血压",
    "diabetes": "糖尿病",
    "chd": "冠心病",
    "stroke": "脑卒中",
    "cvd": "心血管疾病",
    "dyslipidemia": "血脂异常",
    # 以下为扩充项
    "fatty_liver": "脂肪肝",
    "ckd": "慢性肾脏病",
    "hyperuricemia": "高尿酸血症",
    "copd": "慢性阻塞性肺疾病",
    "asthma": "哮喘",
    "thyroid": "甲状腺疾病",
    "osteoporosis": "骨质疏松",
    "anemia": "贫血",
    "gout": "痛风",
    "arrhythmia": "心律失常",
    "heart_failure": "心力衰竭",
    "gastric_ulcer": "消化性溃疡",
    "gastritis": "慢性胃炎",
    "depression": "抑郁障碍",
    "anxiety": "焦虑障碍",
    "sleep_apnea": "睡眠呼吸暂停",
}

# 自定义编码前缀。用户自己命名的病症落 custom:<原话>，不改写也仍然是合法值
CUSTOM_PREFIX = "custom:"

# 前端下拉用的有序列表：先常见慢病，再其他。值即编码，展示用中文
HISTORY_OPTIONS: list[tuple[str, str]] = list(HISTORY_CODES.items())

# 口语别名 → 预置编码。只用来「建议」规范名，不自动改写：
# 用户命名的说法与规范名不一致时，必须由用户在确认卡上点过才改用规范名，
# 被拒绝就按原话保留成 custom: 条目。
HISTORY_ALIASES: dict[str, str] = {
    "高血压病": "hypertension",
    "血压高": "hypertension",
    "血糖高": "diabetes",
    "糖尿病史": "diabetes",
    "冠心病史": "chd",
    "心梗": "chd",
    "心肌梗死": "chd",
    "脑梗": "stroke",
    "脑梗塞": "stroke",
    "脑卒中史": "stroke",
    "中风": "stroke",
    "血脂高": "dyslipidemia",
    "高血脂": "dyslipidemia",
    "脂肪肝": "fatty_liver",
    "脂肪性肝病": "fatty_liver",
    "肾功能不全": "ckd",
    "慢性肾病": "ckd",
    "尿酸高": "hyperuricemia",
    "痛风": "gout",
    "慢阻肺": "copd",
    "哮喘": "asthma",
    "甲减": "thyroid",
    "甲亢": "thyroid",
    "甲状腺结节": "thyroid",
    "骨质疏松症": "osteoporosis",
    "贫血": "anemia",
    "心律不齐": "arrhythmia",
    "心衰": "heart_failure",
    "胃溃疡": "gastric_ulcer",
    "胃炎": "gastritis",
    "抑郁症": "depression",
    "焦虑症": "anxiety",
    "睡眠呼吸暂停": "sleep_apnea",
    "打鼾憋醒": "sleep_apnea",
}


def is_custom_code(condition_code: str) -> bool:
    return (condition_code or "").startswith(CUSTOM_PREFIX)


def custom_code_of(label: str) -> str:
    """把用户的原话包成自定义编码。原话原样保留在编码里，不做替换。"""
    return CUSTOM_PREFIX + (label or "").strip()


def display_name(condition_code: str, condition_label: str | None = None) -> str:
    """既往史条目的展示名。

    三档回退：自定义条目的 label → 预置编码查表 → 兜底原样返回编码。
    兜底那档是给历史脏数据留的，正常路径不该走到。
    """
    label = (condition_label or "").strip()
    if label:
        return label
    code = (condition_code or "").strip()
    if code in HISTORY_CODES:
        return HISTORY_CODES[code]
    if is_custom_code(code):
        # 自定义条目没写 label 时，把前缀剥掉当展示名，总比显示 custom:xxx 好
        return code[len(CUSTOM_PREFIX) :] or code
    return code


def suggest_normalize(label: str) -> dict[str, Any] | None:
    """给用户自定义的病名找一个预置编码。

    只返回建议，不落库。命中别名表或与预置中文名互相包含时算命中。
    返回 {"code", "label"}，找不到返回 None。
    """
    name = (label or "").strip()
    if not name:
        return None
    if name in HISTORY_CODES:
        return {"code": name, "label": HISTORY_CODES[name]}
    alias = HISTORY_ALIASES.get(name)
    if alias:
        return {"code": alias, "label": HISTORY_CODES[alias]}
    # 「高血压二期」「糖尿病并发症」这类带后缀的说法，用包含关系认主干
    for code, standard in HISTORY_CODES.items():
        if len(standard) >= 3 and (standard in name or name in standard):
            return {"code": code, "label": standard}
    for alias_name, alias_code in HISTORY_ALIASES.items():
        if len(alias_name) >= 3 and (alias_name in name or name in alias_name):
            return {"code": alias_code, "label": HISTORY_CODES[alias_code]}
    return None