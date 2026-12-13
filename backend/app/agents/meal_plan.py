"""三餐菜谱生成。

用户要的是「今天吃什么、明天吃什么」的具体三餐，而不是笼统的「注意饮食」。
优先让模型按天给出早/中/晚的具体菜名与搭配，并排除过敏源；模型不可用或返回不合规时
回落到内置的均衡菜谱轮换，保证任何环境下都有可执行的三餐。

菜谱只作饮食建议，不写剂量与疗效；安全护栏在 plan_validator 里另有兜底。
"""

import json
from datetime import date, timedelta
from typing import Any

from app.core.logging import get_logger

log = get_logger(__name__)

MEAL_SLOTS: tuple[tuple[str, str, int], ...] = (
    # (槽位, 默认时间, 预计分钟)
    ("早餐", "07:30", 20),
    ("午餐", "12:00", 30),
    ("晚餐", "18:30", 30),
)

# 兜底菜谱库：每项是 (菜名, 搭配说明)。按天轮换，命中过敏源关键词的会被跳过。
#
# 按目标分库。原先是单一一套，不管要增肌还是减脂，模型不可用时端上来的都是
# 「小米粥配蒸南瓜」——用户第一眼就看出来是套模板。现在增肌有加餐和足量主食，
# 减脂主食减半、蛋白顶住，控糖压精制碳水。
_FALLBACK: dict[str, dict[str, list[tuple[str, str]]]] = {
    "general": {
        "早餐": [
            ("燕麦牛奶配水煮蛋", "燕麦 50g 用热牛奶冲泡，配水煮蛋一个，加一小把坚果"),
            ("全麦面包配豆浆", "两片全麦面包，一杯无糖豆浆，配一个鸡蛋"),
            ("小米粥配凉拌菜", "小米粥一碗，凉拌黄瓜或木耳，配一个白煮蛋"),
            ("蒸红薯配牛奶", "一个中等红薯蒸熟，一杯牛奶，配几颗圣女果"),
        ],
        "午餐": [
            ("杂粮饭配清蒸鱼", "半碗杂粮饭，清蒸鱼一份，炒时蔬一份"),
            ("米饭配番茄炒蛋和青菜", "一小碗米饭，番茄炒蛋，清炒绿叶菜"),
            ("荞麦面配鸡胸肉", "一碗荞麦面，水煮鸡胸肉，焯西兰花"),
            ("杂粮饭配豆腐和青菜", "半碗杂粮饭，家常豆腐，清炒菜心"),
        ],
        "晚餐": [
            ("小米粥配蒸南瓜和青菜", "小米粥一碗，蒸南瓜，清炒时蔬，分量偏少"),
            ("杂粮饭配清炒虾仁", "小半碗杂粮饭，清炒虾仁，凉拌菠菜"),
            ("蔬菜汤配鸡蛋", "一碗蔬菜汤，一个水煮蛋，少量主食"),
            ("藜麦饭配香菇青菜", "小半碗藜麦饭，香菇炒青菜，清淡少油"),
        ],
    },
    "muscle": {
        "早餐": [
            ("鸡蛋牛奶燕麦碗", "燕麦 60g 加牛奶 300ml，两个水煮蛋，一把坚果，一根香蕉"),
            ("全麦三明治配豆浆", "两片全麦面包夹鸡蛋与生菜，无糖豆浆 300ml，配一小把核桃"),
            ("牛肉粥配鸡蛋", "牛肉末 50g 煮粥一碗，配两个水煮蛋，一碟凉拌菠菜"),
            ("希腊酸奶配杂粮馒头", "无糖希腊酸奶 200g 加燕麦与蓝莓，杂粮馒头一个，鸡蛋一个"),
        ],
        "午餐": [
            ("米饭配香煎鸡胸和西兰花", "米饭一碗半，鸡胸肉 150g 少油香煎，西兰花 200g，淋少量橄榄油"),
            ("杂粮饭配牛肉炒彩椒", "杂粮饭一碗半，牛里脊 120g 与彩椒同炒，配一碗紫菜蛋花汤"),
            ("意面配番茄牛肉末", "全麦意面 100g（干重），牛肉末 120g 番茄炖，配一份拌菠菜"),
            ("米饭配清蒸鲈鱼和豆腐", "米饭一碗半，鲈鱼 150g 清蒸，北豆腐 100g，炒时蔬一份"),
        ],
        "晚餐": [
            ("杂粮饭配虾仁炒蛋", "杂粮饭一碗，虾仁 100g 炒蛋两个，焯西兰花 150g"),
            ("米饭配香菇滑鸡和青菜", "米饭一碗，鸡腿肉 120g 与香菇同烧，清炒油麦菜 150g"),
            ("红薯配烤鸡腿和牛奶", "中等红薯一个，去皮鸡腿 130g 烤制，牛奶 250ml，蔬菜沙拉一份"),
            ("藜麦饭配三文鱼和芦笋", "藜麦饭一碗，三文鱼 120g 少油煎，芦笋 150g"),
        ],
        # 增肌的加餐：训练前后补蛋白，不是「顺便吃点零食」
        "加餐": [
            ("酸奶配坚果", "无糖酸奶 150g 加杏仁十颗左右"),
            ("鸡蛋配全麦面包", "一个水煮蛋，一片全麦面包"),
        ],
    },
    "fat_loss": {
        "早餐": [
            ("鸡蛋配无糖豆浆", "两个水煮蛋，无糖豆浆 300ml，一根黄瓜"),
            ("燕麦配脱脂牛奶", "燕麦 30g 用脱脂牛奶冲泡，配一个蛋白和半根玉米"),
            ("蔬菜蛋饼配牛奶", "两个鸡蛋加菠菜摊成蛋饼，脱脂牛奶 200ml"),
            ("杂粮粥配凉拌菜", "杂粮粥小半碗，凉拌木耳黄瓜，一个水煮蛋"),
        ],
        "午餐": [
            ("鸡胸肉沙拉配杂粮饭", "鸡胸肉 120g，大份生菜番茄黄瓜，杂粮饭小半碗，油醋汁"),
            ("清蒸鱼配焯青菜", "鲈鱼 120g 清蒸，青菜 250g 焯水，红薯半个当主食"),
            ("牛肉片配大量蔬菜", "牛里脊 100g 少油快炒，配西兰花与胡萝卜，米饭小半碗"),
            ("虾仁豆腐配杂粮饭", "虾仁 100g 与豆腐同烧，杂粮饭小半碗，凉拌菠菜"),
        ],
        "晚餐": [
            ("蔬菜汤配鸡蛋", "一大碗蔬菜汤，两个水煮蛋，不吃主食"),
            ("清炒虾仁配西兰花", "虾仁 100g 清炒，西兰花 250g，南瓜两小块"),
            ("豆腐菌菇汤配鸡胸", "豆腐 100g 菌菇汤一碗，鸡胸肉 80g 水煮，凉拌黄瓜"),
            ("番茄龙利鱼配青菜", "龙利鱼 120g 番茄炖，青菜 200g，玉米半根"),
        ],
    },
    "glucose": {
        "早餐": [
            ("杂粮馒头配鸡蛋豆浆", "杂粮馒头一个，水煮蛋一个，无糖豆浆 250ml"),
            ("荞麦面配青菜鸡蛋", "荞麦面 60g（干重），青菜一把，鸡蛋一个，少油"),
            ("燕麦配牛奶和坚果", "钢切燕麦 40g 用牛奶煮，配几颗杏仁，不加糖"),
            ("杂粮粥配凉拌豆干", "杂粮粥小半碗，凉拌豆干与菠菜，一个水煮蛋"),
        ],
        "午餐": [
            ("杂粮饭配清蒸鱼和蔬菜", "杂粮饭小半碗，鲈鱼 120g 清蒸，蔬菜 250g 占盘子一半"),
            ("荞麦面配鸡胸和西兰花", "荞麦面 80g（干重），鸡胸 100g，西兰花 200g"),
            ("糙米饭配虾仁豆腐", "糙米饭小半碗，虾仁 100g 与豆腐同烧，清炒菜心"),
            ("杂粮饭配牛肉炒芹菜", "杂粮饭小半碗，牛肉 100g 与芹菜同炒，凉拌海带丝"),
        ],
        "晚餐": [
            ("蔬菜汤配鸡蛋和杂粮饭", "蔬菜汤一碗，水煮蛋一个，杂粮饭小半碗"),
            ("清蒸鱼配焯青菜", "鱼 120g 清蒸，青菜 250g，红薯小块一个"),
            ("豆腐虾仁配杂粮饭", "豆腐 100g 与虾仁同烧，杂粮饭小半碗，拌菠菜"),
            ("鸡胸肉配杂蔬", "鸡胸肉 100g 水煮，西兰花与胡萝卜共 250g，玉米半根"),
        ],
    },
    "pressure": {
        "早餐": [
            ("燕麦牛奶配鸡蛋", "燕麦 50g 用牛奶冲泡，一个水煮蛋，无盐坚果一小把"),
            ("蒸红薯配豆浆", "红薯一个，无糖豆浆 300ml，一个鸡蛋"),
            ("杂粮粥配凉拌菠菜", "杂粮粥一碗，凉拌菠菜（少盐），一个水煮蛋"),
            ("全麦面包配香蕉", "全麦面包两片，香蕉一根，低脂牛奶 250ml"),
        ],
        "午餐": [
            ("杂粮饭配清蒸鱼", "杂粮饭半碗，清蒸鲈鱼 120g（不放酱油），焯青菜 250g"),
            ("米饭配白灼虾和蔬菜", "米饭一小碗，白灼虾 120g，清炒芥蓝 200g，醋少量调味"),
            ("杂粮饭配豆腐和菌菇", "杂粮饭半碗，豆腐 150g 与菌菇同烧，清炒菜心"),
            ("荞麦面配鸡胸和番茄", "荞麦面 80g，鸡胸 100g 水煮，番茄一个，少盐"),
        ],
        "晚餐": [
            ("小米粥配蒸南瓜和青菜", "小米粥一碗，蒸南瓜，清炒时蔬（少盐少油）"),
            ("杂粮饭配香菇青菜", "杂粮饭小半碗，香菇炒青菜，一碗紫菜汤（不额外加盐）"),
            ("蔬菜汤配鸡蛋", "蔬菜汤一碗，水煮蛋一个，红薯小块一个"),
            ("藜麦饭配清炒虾仁", "藜麦饭小半碗，清炒虾仁 100g，凉拌菠菜"),
        ],
    },
}

_MEAL_CATEGORY = "meal"

# 用户目标决定三餐结构。同一个「7 天计划」，增肌和减脂的三餐不该是同一份。
# 这里给的是「结构差异」而不是「换几道菜名」：增肌要加餐、蛋白质量上去；
# 减脂要控总量、提高蛋白占比；控糖要压精制碳水。没有这个映射，
# 模型只会照着系统提示词里的「清淡少油」写，每份计划开头几天长得一模一样
GOAL_NUTRITION = {
    "muscle": (
        "增肌",
        "每餐保证优质蛋白（鸡蛋、奶、鱼、禽、瘦肉、豆制品），早餐也要有蛋白；"
        "主食不能过少，训练日前后可加一次加餐（如酸奶配坚果、鸡蛋）；"
        "总量略高于日常，不要刻意节食。",
    ),
    "fat_loss": (
        "减脂",
        "控制总能量，主食减到小半碗并优先全谷物；每餐先吃蔬菜再吃蛋白；"
        "蛋白质要够（避免掉肌肉），少油烹调，不加含糖饮料与甜点。",
    ),
    "glucose": (
        "控糖",
        "主食定量、粗细搭配，优先低升糖的全谷物与杂豆；"
        "进餐顺序先蔬菜、再蛋白、后主食；水果限量并在两餐之间吃。",
    ),
    "pressure": (
        "控压",
        "每日食盐控制在 5 克以内，少用酱油蚝油与加工肉；"
        "多安排富钾的新鲜蔬果与豆类，烹调以蒸煮炖为主。",
    ),
    "general": (
        "平衡膳食",
        "荤素搭配、粗细搭配，三餐规律，少油少盐少糖。",
    ),
}

# 目标词表：用户原话里的关键词优先，命中即用
GOAL_KEYWORDS = (
    ("muscle", ("增肌", "长肌肉", "肌肉量", "力量训练", "增重")),
    ("fat_loss", ("减脂", "减肥", "瘦身", "掉秤", "控制体重")),
    ("glucose", ("控糖", "血糖", "糖尿病", "降糖")),
    ("pressure", ("控压", "血压", "高血压", "降压")),
)


def resolve_goal(goal_text: str | None, dimensions: list[str] | None = None) -> str:
    """把目标归到一个营养方向。

    先看用户原话（「增肌」「减脂」），再看风险维度兜底。
    两处都没有就按平衡膳食处理，不假装知道用户想干什么。
    """
    text = (goal_text or "").strip()
    if text:
        for key, words in GOAL_KEYWORDS:
            if any(word in text for word in words):
                return key
    for dimension in dimensions or []:
        if dimension == "metabolic":
            return "glucose"
        if dimension == "cardiovascular":
            return "pressure"
    return "general"


def _goal_block(goal_text: str | None, dimensions: list[str] | None) -> str:
    key = resolve_goal(goal_text, dimensions)
    label, guide = GOAL_NUTRITION[key]
    return f"饮食目标：{label}。{guide}"


# 目标对应的检索词。知识库里没有专门的增肌/减脂营养资料，
# 所以目标这一路只查「能落到具体食材」的通用句（蛋白来源、主食选择），
# 结构上的差异由 GOAL_NUTRITION 直接写进提示词，不指望检索给出。
# 特别注意不要拿「增肌 蛋白质 摄入量」去查：会命中慢性肾病指南里的
# 「限制蛋白质」，与增肌目标正好相反
GOAL_QUERY = {
    # 增肌要查的是「每天每公斤体重多少克」这个结论本身，不是泛泛的蛋白来源。
    # 实测「优质蛋白质来源 鱼禽蛋奶豆」只召回钙与盐的段落，真正讲蛋白量的
    # ISSN 立场反而排不进来
    "muscle": "增肌 每日蛋白质 总量 每公斤体重",
    "fat_loss": "控制总能量 全谷物 蔬菜 少油 烹调方式",
    "glucose": "主食定量 全谷物 杂豆 低血糖生成指数 进餐顺序",
    "pressure": "每日食盐 烹调油 富钾蔬果 蒸煮炖",
    "general": "成人平衡膳食 谷类 蔬菜 蛋白质 搭配",
}

# 维度对应的检索口径。直接拿维度名去查会召回「危险因素」「运动指导」这类段落，
# 要的是这三餐怎么配，所以带上具体食材与量的限定词。实测这两组词能把
# 「每日食盐 5 克」「蔬菜 500 克」「主食定量优先全谷物」这类可直接落到菜谱的句子顶上来
DIMENSION_QUERY = {
    "cardiovascular": "高血压 每日食盐 烹调油 蔬菜 搭配",
    "metabolic": "糖尿病 主食 全谷物 蔬菜 蛋白质 搭配",
    "sleep": "晚餐 睡眠 咖啡因 进食时间 搭配",
    "mental": "情绪 压力 规律进餐 饮食 搭配",
    "lifestyle": "成人平衡膳食 一日三餐 谷类 蔬菜 搭配",
}

DIMENSION_LABEL = {
    "cardiovascular": "心血管",
    "metabolic": "代谢",
    "sleep": "睡眠",
    "mental": "心理",
    "lifestyle": "生活方式",
}


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split())


def _allergy_blocked(text: str, allergies: list[str]) -> bool:
    haystack = text.lower()
    for allergen in allergies:
        token = _clean(allergen).lower()
        if token and token in haystack:
            return True
    return False


def _fallback_day(
    day_index: int,
    current: date,
    allergies: list[str],
    goal_key: str = "general",
) -> list[dict[str, Any]]:
    """按天轮换内置菜谱，跳过命中过敏源的搭配。

    菜库按目标分开取：增肌和减脂拿到的是两套完全不同的搭配，
    不再出现「不管要干什么，开头三天都是小米粥配南瓜」。
    """
    library = _FALLBACK.get(goal_key) or _FALLBACK["general"]
    tasks = []
    for slot, time_str, minutes in MEAL_SLOTS:
        options = library.get(slot) or _FALLBACK["general"][slot]
        # 从当天索引开始往后找一个不过敏的搭配
        chosen = None
        for offset in range(len(options)):
            name, detail = options[(day_index + offset) % len(options)]
            if not _allergy_blocked(f"{name} {detail}", allergies):
                chosen = (name, detail)
                break
        if chosen is None:
            chosen = options[day_index % len(options)]
        name, detail = chosen
        tasks.append(
            {
                "title": f"{slot} · {name}",
                "category": _MEAL_CATEGORY,
                "description": detail,
                "scheduled_date": current,
                "scheduled_time": time_str,
                "frequency": "daily",
                "duration_minutes": minutes,
                "completion_criteria": f"按这份搭配吃{slot}，别额外加含糖饮料",
                "checkin_type": "boolean",
            }
        )
    # 增肌多一档加餐：只加蛋白，不是加零食
    snacks = library.get("加餐")
    if snacks:
        name, detail = snacks[day_index % len(snacks)]
        tasks.append(
            {
                "title": f"加餐 · {name}",
                "category": _MEAL_CATEGORY,
                "description": detail,
                "scheduled_date": current,
                "scheduled_time": "16:00",
                "frequency": "daily",
                "duration_minutes": 10,
                "completion_criteria": "训练前后补充，别用含糖饮料代替",
                "checkin_type": "boolean",
            }
        )
    return tasks


def _fallback_meals(days: int, start: date, allergies: list[str], goal_key: str = "general") -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for index in range(days):
        tasks.extend(_fallback_day(index, start + timedelta(days=index), allergies, goal_key))
    return tasks


_SYSTEM_PROMPT = (
    "你是一名注册营养师，为一位用户制定逐日的家常三餐。要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"days\":[{\"breakfast\":{\"name\":\"\",\"detail\":\"\"},\"lunch\":{...},\"dinner\":{...}}]}，"
    "数组长度必须等于给定天数，顺序对应第 1 天到最后一天。\n"
    "2. name 是具体菜名，detail 是简明搭配与做法（一句话，含大致分量），不要出现剂量、疗效、药名。\n"
    "3. 严格排除用户过敏源，任何含过敏源的菜都不能出现。\n"
    "4. 荤素搭配，适合中国家庭日常操作。\n"
    "5. 不写「建议就医」「遵医嘱」这类话，那不是菜谱内容。\n"
    "6. 如果给出了膳食依据，菜品的搭配方向必须与依据一致（例如限盐、控制精制碳水、增加膳食纤维），"
    "但不要把依据原文抄进 detail，要说人话。\n"
    "7. 营养结构必须服从用户的目标：说增肌就要蛋白质充足、主食不少；说减脂就要控总量、蛋白顶住；"
    "说控糖就要压精制碳水。目标比「清淡少油」优先级高，两者冲突时按目标来。\n"
    "8. 每天的菜不要重复。同一份计划里，七天的早中晚都不该出现雷同搭配。"
)


def _evidence_lines(evidence: list[dict[str, Any]]) -> str:
    """把检索到的膳食依据压成几行提示词。

    只取能直接落到菜谱的句子：含数量、含具体食材、讲搭配或进餐方式。
    「不能替代药物」「咨询医生」这类安全性表述对生成菜名没有帮助，
    整段灌进去只会把「逐日菜谱」这件事从提示词里挤掉。

    每条依据挑一句，且方向不重复：三条都写「每天食盐 5 克」，模型只会照着写三遍限盐，
    主食和蛋白质怎么配反而没人说。
    """
    lines = []
    used_topics: set[str] = set()
    for item in evidence[:3]:
        title = _clean(item.get("title"))
        content = _clean(item.get("content"))
        if not content:
            continue
        sentences = [part.strip() for part in content.replace("；", "。").split("。") if part.strip()]
        picked = None
        for sentence in sentences:
            if not _is_dietary(sentence):
                continue
            topic = _topic_of(sentence)
            if topic in used_topics:
                continue
            used_topics.add(topic)
            picked = sentence
            break
        if picked is None:
            # 这条依据里没有新方向的句子，跳过，别拿重复的凑数
            continue
        lines.append(f"- 《{title}》{picked[:180]}")
    return "\n".join(lines)


def _topic_of(sentence: str) -> str:
    """把一句依据归到一个方向，用来去重。"""
    if any(word in sentence for word in ("盐", "钠", "调味品")):
        return "salt"
    if any(word in sentence for word in ("油", "脂肪", "胆固醇", "反式")):
        return "fat"
    if any(word in sentence for word in ("全谷物", "杂豆", "主食", "米面", "薯")):
        return "staple"
    if any(word in sentence for word in ("蔬菜", "水果")):
        return "produce"
    if any(word in sentence for word in ("蛋白质", "鱼", "禽", "蛋", "奶", "豆制品", "瘦肉")):
        return "protein"
    if any(word in sentence for word in ("膳食纤维",)):
        return "fiber"
    if any(word in sentence for word in ("进餐", "定时", "定量", "顺序")):
        return "habit"
    return "other"


def _is_dietary(sentence: str) -> bool:
    """判断一句依据能不能用来配菜。

    满足下面任一条就算有用：
    1. 含具体数量（克、毫升、份、碗）——能直接落到配菜的分量；
    2. 含明确的烹饪指令（定量、限制、少油、优先选择、增加）——能落到菜谱方向。

    纯安全性表述（药物、就医、咨询医生、停药）不算，那属于评估链路该说的话，
    混进菜谱提示词只会把「逐日三餐」挤掉。
    """
    if any(word in sentence for word in ("不能替代", "咨询医生", "遵医嘱", "用药", "停药", "就医", "医师")):
        return False
    meal = any(
        word in sentence
        for word in (
            "主食", "蔬菜", "水果", "蛋白质", "膳食纤维", "食盐", "盐", "油",
            "鱼", "肉", "豆", "奶", "蛋", "谷", "进餐", "搭配", "全谷物", "杂豆", "糖",
        )
    )
    if not meal:
        return False
    amount = any(unit in sentence for unit in ("克", "毫升", "份", "两", "碗", "%"))
    directive = any(
        word in sentence
        for word in ("定量", "限制", "控制", "少油", "少盐", "优先", "增加", "适量", "减少", "避免", "充足")
    )
    return amount or directive


async def retrieve_evidence(
    retriever,
    dimensions: list[str],
    allergies: list[str],
    top_k: int = 3,
    goal: str | None = None,
) -> list[dict[str, Any]]:
    """按健康维度与营养目标检索膳食依据。

    每个维度查一次，同一份资料只留一条，避免三档取回同一段。
    检索失败一律返回空列表：没有依据时照常生成菜谱，不能因为检索挂了就不做饭。
    """
    if retriever is None:
        return []
    queries: list[tuple[str, str | None]] = []
    for dimension in dimensions or []:
        queries.append((DIMENSION_QUERY.get(dimension, f"{DIMENSION_LABEL.get(dimension, dimension)} 饮食安排"), dimension))
    # 目标不同，要查的东西也不同：增肌要蛋白与能量，减脂要控能量，控糖要主食选择
    goal_key = resolve_goal(goal, dimensions)
    goal_query = GOAL_QUERY.get(goal_key)
    if goal_query:
        queries.insert(0, (goal_query, None))
    if not queries:
        queries.append(("成人平衡膳食 一日三餐 搭配", None))
    if allergies:
        queries.append((f"{'、'.join(allergies)} 过敏 饮食禁忌", None))

    seen: set[str] = set()
    evidence: list[dict[str, Any]] = []
    for query, dimension in queries:
        try:
            hits = await retriever.search(query, dimension=dimension, top_k=top_k)
        except Exception as exc:  # 检索通道挂了不该挡住菜谱生成
            log.warning("meal evidence retrieve failed query=%s err=%s", query, exc)
            continue
        for item in hits:
            key = getattr(item, "chunk_id", "") or f"{getattr(item, 'source_id', '')}:{_clean(getattr(item, 'content', ''))[:40]}"
            if key in seen:
                continue
            seen.add(key)
            evidence.append(
                {
                    "title": getattr(item, "title", ""),
                    "content": getattr(item, "content", ""),
                    "source_id": getattr(item, "source_id", ""),
                }
            )
            if len(evidence) >= 4:
                return evidence
    return evidence


def _dimension_text(dimensions: list[str]) -> str:
    """把维度 key 翻成中文再给模型。

    直接传 cardiovascular / metabolic 这类键时，模型偶尔会在 detail 里冒出英文，
    也会因为看不懂而跑偏。翻译一次成本极低。
    """
    labels = [DIMENSION_LABEL.get(item, item) for item in dimensions if item]
    return "、".join(labels) if labels else "一般健康管理"


def _user_prompt(
    days: int,
    allergies: list[str],
    dimensions: list[str],
    evidence: list[dict[str, Any]] | None = None,
    goal: str | None = None,
    avoid_dishes: list[str] | None = None,
) -> str:
    allergy_text = "、".join(allergies) if allergies else "无"
    dim_text = _dimension_text(dimensions)
    parts = [
        f"天数：{days} 天。",
        # 目标放在最前面：这是决定三餐结构的东西，混在维度里只会被当成一句背景话
        _goal_block(goal, dimensions),
        f"过敏源（必须完全避开，含这些食材的菜一律不要）：{allergy_text}。",
        f"需要兼顾的健康方向：{dim_text}。",
    ]
    block = _evidence_lines(evidence or [])
    if block:
        parts.append(f"膳食依据（菜品方向要与之一致）：\n{block}")
    if avoid_dishes:
        # 用户刚说过「前几天都是这些」，再端上来同一批菜等于没听
        used = "、".join(avoid_dishes[:40])
        parts.append(f"以下是这份计划里已经安排过的菜，不要再重复：{used}。")
    parts.append(f"请生成连续 {days} 天的早餐、午餐、晚餐。")
    return "\n".join(parts)


def _parse_llm_day(raw: str, day: date, allergies: list[str]) -> list[dict[str, Any]] | None:
    """解析模型返回的单日 JSON。任何不合规都返回 None 让调用方回落。"""
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        begin, end = text.find("{"), text.rfind("}")
        if begin == -1 or end == -1 or end <= begin:
            return None
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return None
    entry = parsed if isinstance(parsed, dict) else None
    if not entry:
        return None
    tasks: list[dict[str, Any]] = []
    for slot, time_str, minutes in MEAL_SLOTS:
        key = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner"}[slot]
        meal = entry.get(key)
        if not isinstance(meal, dict):
            return None
        name = _clean(meal.get("name"))
        detail = _clean(meal.get("detail"))
        if not name:
            return None
        if _allergy_blocked(f"{name} {detail}", allergies):
            log.warning("meal plan violated allergy filter, fallback. name=%s", name)
            return None
        tasks.append(
            {
                "title": f"{slot} · {name}",
                "category": _MEAL_CATEGORY,
                "description": detail,
                "scheduled_date": day,
                "scheduled_time": time_str,
                "frequency": "daily",
                "duration_minutes": minutes,
                "completion_criteria": f"按这份搭配吃{slot}，别额外加含糖饮料",
                "checkin_type": "boolean",
            }
        )
    return tasks


def _parse_llm_days(raw: str, days: int, start: date, allergies: list[str]) -> list[dict[str, Any]] | None:
    """解析模型返回的 JSON。任何不合规都返回 None 让调用方回落，不半信半疑地采用。"""
    text = (raw or "").strip()
    if not text:
        return None
    # 容忍 ```json 包裹
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # 退一步：截取第一个 { 到最后一个 }
        begin, end = text.find("{"), text.rfind("}")
        if begin == -1 or end == -1 or end <= begin:
            return None
        try:
            parsed = json.loads(text[begin : end + 1])
        except json.JSONDecodeError:
            return None
    day_list = parsed.get("days") if isinstance(parsed, dict) else None
    if not isinstance(day_list, list) or len(day_list) < days:
        return None

    tasks: list[dict[str, Any]] = []
    for index in range(days):
        entry = day_list[index]
        if not isinstance(entry, dict):
            return None
        current = start + timedelta(days=index)
        for slot, time_str, minutes in MEAL_SLOTS:
            key = {"早餐": "breakfast", "午餐": "lunch", "晚餐": "dinner"}[slot]
            meal = entry.get(key)
            if not isinstance(meal, dict):
                return None
            name = _clean(meal.get("name"))
            detail = _clean(meal.get("detail"))
            if not name:
                return None
            if _allergy_blocked(f"{name} {detail}", allergies):
                # 模型没守住过敏源，宁可回落也不用可疑菜谱
                log.warning("meal plan violated allergy filter, fallback. name=%s", name)
                return None
            tasks.append(
                {
                    "title": f"{slot} · {name}",
                    "category": _MEAL_CATEGORY,
                    "description": detail,
                    "scheduled_date": current,
                    "scheduled_time": time_str,
                    "frequency": "daily",
                    "duration_minutes": minutes,
                    "completion_criteria": f"按这份搭配吃{slot}，别额外加含糖饮料",
                    "checkin_type": "boolean",
                }
            )
    return tasks


async def generate_meals(
    days: int,
    start: date,
    allergies: list[str] | None = None,
    dimensions: list[str] | None = None,
    llm=None,
    agent: str = "plan",
    retriever=None,
    goal: str | None = None,
    avoid_dishes: list[str] | None = None,
) -> list[dict[str, Any]]:
    """生成逐日三餐任务。优先用模型，失败或不合规时回落到内置轮换。

    retriever 传进来时先查知识库，把膳食依据一起交给模型。早先只传 llm，
    菜谱全靠模型自己编，和知识库里的限盐、控碳水这些结论完全脱钩——
    用户看到的「低盐」只是模型的通用说法，不是我们那份指南里的要求。

    goal 是用户的目标原话（「增肌」「减脂」）。早先这个参数压根没往餐食这层传，
    用户说「增肌一定要按增肌合理去生成」，实际拿到的还是通用清淡三餐，
    每份计划开头几天都长一个样。
    """
    days = max(1, int(days))
    allergy_list = [item for item in (allergies or []) if item]
    dimension_list = [item for item in (dimensions or []) if item]

    if llm is not None and getattr(llm, "ready", False):
        evidence = await retrieve_evidence(retriever, dimension_list, allergy_list, goal=goal)
        raw = await llm.try_complete(
            _SYSTEM_PROMPT,
            _user_prompt(days, allergy_list, dimension_list, evidence, goal, avoid_dishes),
            temperature=0.4,
            agent=agent,
        )
        if raw:
            parsed = _parse_llm_days(raw, days, start, allergy_list)
            if parsed:
                log.info("meal plan generated by llm days=%s evidence=%s goal=%s", days, len(evidence), resolve_goal(goal, dimension_list))
                return parsed
            # 把原文长度记下来：模型输出被 max_tokens 截断时只是 JSON 不完整，
            # 只看「unusable」查不出是被截断还是天数不够
            log.warning(
                "meal plan llm output unusable days=%s raw_len=%s evidence=%s",
                days,
                len(raw),
                len(evidence),
            )

    goal_key = resolve_goal(goal, dimension_list)
    return _fallback_meals(days, start, allergy_list, goal_key)


_SINGLE_DAY_SYSTEM_PROMPT = (
    "你是一名注册营养师，为一位用户制定某一天的家常三餐。要求：\n"
    "1. 只输出 JSON，不要解释。格式为 {\"breakfast\":{\"name\":\"\",\"detail\":\"\"},\"lunch\":{...},\"dinner\":{...}}。\n"
    "2. name 是具体菜名，detail 是简明搭配与做法（一句话，含大致分量），不要出现剂量、疗效、药名。\n"
    "3. 严格排除用户过敏源，任何含过敏源的菜都不能出现。\n"
    "4. 按用户当天的口味要求安排，用户明确要的口味必须体现出来；没有口味要求时才按清淡、少油少盐安排。\n"
    "5. 荤素搭配，适合中国家庭日常操作。"
)


def _single_day_prompt(
    day: date,
    allergies: list[str],
    dimensions: list[str],
    preference: str = "",
    evidence: list[dict[str, Any]] | None = None,
    goal: str | None = None,
) -> str:
    allergy_text = "、".join(allergies) if allergies else "无"
    dim_text = _dimension_text(dimensions)
    lines = [
        f"日期：{day.isoformat()}。",
        _goal_block(goal, dimensions),
        f"过敏源（必须完全避开，含这些食材的菜一律不要）：{allergy_text}。",
        f"需要兼顾的健康方向：{dim_text}。",
    ]
    block = _evidence_lines(evidence or [])
    if block:
        lines.append(f"膳食依据（菜品方向要与之一致）：\n{block}")
    # 用户当天的口味要求优先于通用清淡原则：他说想吃辣就得有辣，
    # 否则改完三餐和没改一样，等于没听
    if preference.strip():
        lines.append(f"用户对这天三餐的要求（必须照做）：{preference.strip()}。")
    lines.append("请只生成这一天的早餐、午餐、晚餐。")
    return "\n".join(lines)


async def generate_meals_for_day(
    day: date,
    allergies: list[str] | None = None,
    dimensions: list[str] | None = None,
    preference: str = "",
    llm=None,
    agent: str = "plan",
    retriever=None,
    goal: str | None = None,
) -> list[dict[str, Any]]:
    """重新生成某一天的三餐。优先用模型，失败或不合规时回落到内置轮换。

    preference 是用户在「改这天的饮食」里写的那句话，必须带进提示词；
    早先这个参数根本不存在，note 收进来就被丢掉了，用户说想吃辣也没用。
    """
    allergy_list = [item for item in (allergies or []) if item]
    dimension_list = [item for item in (dimensions or []) if item]
    wanted = (preference or "").strip()

    if llm is not None and getattr(llm, "ready", False):
        evidence = await retrieve_evidence(retriever, dimension_list, allergy_list, goal=goal)
        raw = await llm.try_complete(
            _SINGLE_DAY_SYSTEM_PROMPT,
            _single_day_prompt(day, allergy_list, dimension_list, wanted, evidence, goal),
            temperature=0.4,
            agent=agent,
        )
        if raw:
            parsed = _parse_llm_day(raw, day, allergy_list)
            if parsed:
                log.info("meal plan generated by llm day=%s evidence=%s", day, len(evidence))
                return parsed
            log.warning("meal plan llm single day unusable, fallback to rotation")

    return _fallback_day(day.toordinal(), day, allergy_list, resolve_goal(goal, dimension_list))
