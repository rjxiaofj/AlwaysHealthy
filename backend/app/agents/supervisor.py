import re

from app.agents import data_collector

KEYWORDS = {
    "plan_adjust": ("调整计划", "改计划", "换计划", "计划太长", "计划太短", "重新制定"),
    "tracking": ("打卡", "任务", "执行情况", "跟踪", "完成情况", "今天要做什么"),
    "report": ("报告", "历史记录", "上次评估"),
    "assessment": ("评估", "体检", "风险", "检查一下", "帮我看看", "分析一下"),
}

INTENT_STAGE = {
    "assessment": "health_assessment",
    "tracking": "health_tracking",
    "report": "report_query",
    "plan_adjust": "plan_adjust",
    "consult": "consult",
    "small_talk": "small_talk",
}

# 打招呼、确认身份、道谢这一类，没有健康问题也没有身体数据。
# 归到 consult 会被「检索不到片段」挡成一句冷冰冰的拒绝，用户感受就是模型不会说话
GREETINGS = (
    "你好",
    "您好",
    "hi",
    "hello",
    "嗨",
    "在吗",
    "在么",
    "早上好",
    "中午好",
    "下午好",
    "晚上好",
    "早安",
    "晚安",
    "谢谢",
    "多谢",
    "感谢",
    "辛苦了",
    "你是谁",
    "你叫什么",
    "你能做什么",
    "你会什么",
    "怎么用",
    "如何使用",
)

# 这些词一出现就说明用户确实在问健康或平台业务，不能当闲聊打发
DOMAIN_WORDS = (
    "血压",
    "血糖",
    "血脂",
    "体重",
    "身高",
    "腰围",
    "睡眠",
    "心率",
    "体温",
    "bmi",
    "运动",
    "饮食",
    "吃饭",
    "减重",
    "减肥",
    "抽烟",
    "吸烟",
    "喝酒",
    "饮酒",
    "压力",
    "焦虑",
    "抑郁",
    "情绪",
    "失眠",
    "头疼",
    "头痛",
    "头晕",
    "胸痛",
    "胸闷",
    "喘",
    "血糖",
    "体检",
    "用药",
    "吃药",
    "计划",
    "打卡",
    "指标",
    "报告",
    "档案",
    "健康",
    "医生",
    "医院",
    "症状",
)


def _is_greeting(text: str) -> bool:
    """整句话只是招呼语时才算闲聊。

    判断方式是「把招呼词全部挖掉，剩下的几乎没有内容」。这样「你好，我血压 150」
    会剩下「我血压150」判为实质问题，「谢谢，那我还想问睡眠」也会剩下内容，
    不会被一句寒暄挡掉。
    """
    normalized = re.sub(r"[\s，。！？、,.!?~～]+", "", text.lower())
    if not normalized:
        return False
    if any(word in normalized for word in DOMAIN_WORDS):
        return False
    if len(re.findall(r"\d", normalized)) >= 2:
        # 报了一串数字，交给 data_collector 走评估
        return False

    residue = normalized
    hit = False
    # 长词先挖，否则「早上好」会被「好」这类短词拆碎
    for word in sorted(GREETINGS, key=len, reverse=True):
        if word in residue:
            hit = True
            residue = residue.replace(word, "")
    return hit and len(residue) <= 2


def detect(text: str) -> str:
    for intent, words in KEYWORDS.items():
        if any(word in text for word in words):
            return intent
    # 用户直接报了一串身体数据时按评估处理，不必等他说出评估两个字
    if len(data_collector.extract(text)) >= 2:
        return "assessment"
    if _is_greeting(text):
        return "small_talk"
    return "consult"


def describe(intent: str) -> str:
    return INTENT_STAGE.get(intent, "consult")


def plan_duration_from(text: str, default: int = 14) -> int:
    # 只认明确带天数的表达，避免把年龄、体重里的数字当周期
    for match in re.findall(r"(\d{1,2})\s*天", text):
        value = int(match)
        if 7 <= value <= 30:
            return value
    return default