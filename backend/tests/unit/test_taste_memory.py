from app.agents import taste_memory as taste


def test_detect_cooking_style():
    assert taste.detect_cooking_style("红烧肉") == "红烧"
    assert taste.detect_cooking_style("清蒸鲈鱼") == "清蒸"
    assert taste.detect_cooking_style("酱爆鸡丁") == "酱爆"
    assert taste.detect_cooking_style("凉拌黄瓜") == "凉拌"
    assert taste.detect_cooking_style("白灼虾") == "白灼"
    # 识别不出要返回 None，不硬猜。猜错会把「太咸」泛化到错误的一类菜
    assert taste.detect_cooking_style("番茄炒蛋") == "炒"
    assert taste.detect_cooking_style("") is None


def test_long_style_wins():
    """长词优先：水煮鱼不能识别成「煮」。

    「煮」是宽泛类不参与泛化，识别错等于把这道菜的做法信息丢掉。
    """
    assert taste.detect_cooking_style("水煮鱼") == "水煮"
    assert taste.detect_cooking_style("清蒸鲈鱼") == "清蒸"
    assert taste.detect_cooking_style("清炒油麦菜") == "清炒"


def test_broad_style_does_not_generalize():
    """「炒」太宽泛，不参与泛化。

    几乎每道家常菜都是炒，按「炒」降盐等于所有菜一起降，
    反馈就失去区分度，用户下次反而会觉得「说了也没用」。
    """
    updates = taste.feedback_to_profile_updates("salty", "青椒炒牛肉", None)
    assert "salty_style" not in updates
    # 但菜名要记住，这道菜本身仍可被针对
    assert updates["dish_name"] == "青椒炒牛肉"

    # 有调味特征的做法才泛化
    braised = taste.feedback_to_profile_updates("salty", "红烧肉", None)
    assert braised["salty_style"] == "红烧"


def test_salty_feedback_generalizes_to_style():
    """「红烧肉太咸」要泛化到「红烧」这一整类。

    只改单道菜的话，下次吃红烧排骨照样嫌咸。
    """
    updates = taste.feedback_to_profile_updates("salty", "红烧肉", None)
    assert updates["salty_style"] == "红烧"
    assert updates["dish_name"] == "红烧肉"


def test_salty_generalizes_to_multiple_dishes_of_same_style():
    """两道红烧菜都嫌咸，档案里只记一次「红烧」，不重复。"""
    profile = {}
    for dish in ("红烧肉", "红烧排骨"):
        updates = taste.feedback_to_profile_updates("salty", dish, None)
        profile = taste.merge_profile(profile, updates)
    assert profile["salty_styles"] == ["红烧"]


def test_good_feedback_records_loved_dish():
    updates = taste.feedback_to_profile_updates("good", "清蒸鲈鱼", "清蒸")
    profile = taste.merge_profile({}, updates)
    assert profile["loved_dishes"]["清蒸鲈鱼"] == 1

    # 再说一次好吃，次数累加
    profile = taste.merge_profile(profile, updates)
    assert profile["loved_dishes"]["清蒸鲈鱼"] == 2


def test_never_again_removes_from_loved():
    profile = taste.merge_profile({}, taste.feedback_to_profile_updates("good", "红烧肉", "红烧"))
    assert "红烧肉" in profile["loved_dishes"]

    profile = taste.merge_profile(profile, taste.feedback_to_profile_updates("never_again", "红烧肉", "红烧"))
    assert profile["banned_dishes"] == ["红烧肉"]
    # 说不想再吃之后，好评记录要摘掉，否则两处冲突
    assert "红烧肉" not in profile["loved_dishes"]


def test_dish_weight_baseline():
    assert taste.dish_weight("清蒸鲈鱼") == 1.0


def test_dish_weight_loved_boosts_gently():
    """好评只加一点权重，用户要的是「偶尔出现」而不是「多排几次」。

    加分做大的话，一道被夸过的菜会挤掉同类其他菜，几天内反复上桌反而腻。
    """
    assert taste.dish_weight("红烧肉", {"红烧肉": 1}) == 1.15
    assert taste.dish_weight("红烧肉", {"红烧肉": 2}) == 1.3
    # 好评很多次也有封顶
    assert taste.dish_weight("红烧肉", {"红烧肉": 10}) == 1.45


def test_dish_weight_recency_keeps_loved_dish_out():
    """刚吃过的好评菜要排不过没吃过的新菜。

    这是「偶尔出现」的关键：夸过不等于可以连着吃。刚吃过之后权重掉到
    普通新菜以下，系统自然会先安排别的菜，隔几天才轮到它。
    """
    plain = taste.dish_weight("清蒸鲈鱼", recently_eaten=["清蒸鲈鱼"])
    loved = taste.dish_weight("红烧肉", {"红烧肉": 2}, recently_eaten=["红烧肉"])
    fresh = taste.dish_weight("清蒸鲈鱼")

    assert plain == 0.5
    # 浮点相加有误差（1.0 + 0.3 - 0.35），用近似比较
    assert round(loved, 2) == 0.95
    # 刚吃过的好评菜不如一道没吃过的新菜
    assert loved < fresh
    # 但仍高于刚吃过的普通菜（说明它没被彻底压死）
    assert loved > plain


def test_dish_weight_banned_is_zero():
    assert taste.dish_weight("红烧肉", banned_dishes=["红烧肉"]) == 0.0


def test_parse_spice_request_negation_first():
    """否定说法必须先判。

    「不要辣」「我不太能吃辣」里的「辣」如果先被「含辣就算辣」的规则吃掉，
    就会反向理解成用户想要辣。
    """
    assert taste.parse_spice_request("不要辣") == "清淡"
    assert taste.parse_spice_request("不吃辣") == "清淡"
    assert taste.parse_spice_request("我不太能吃辣") == "清淡"
    assert taste.parse_spice_request("别放辣") == "清淡"


def test_parse_spice_request_common_phrases():
    # 「加点辣」中间插了量词，不单独处理匹配不到
    assert taste.parse_spice_request("加点辣") == "微辣"
    assert taste.parse_spice_request("来点辣子") == "微辣"
    assert taste.parse_spice_request("多放点辣椒") == "微辣"
    assert taste.parse_spice_request("要重辣") == "重辣"
    assert taste.parse_spice_request("中辣就行") == "中辣"
    assert taste.parse_spice_request("清淡一点") == "清淡"


def test_parse_spice_request_returns_none_when_silent():
    """没说就不猜，返回 None 让上层按原值处理。"""
    assert taste.parse_spice_request("随便") is None
    assert taste.parse_spice_request("") is None


def test_bump_spice_caps_at_max():
    assert taste.bump_spice("清淡") == "微辣"
    assert taste.bump_spice("微辣") == "中辣"
    # 已经是重辣就不再往上调
    assert taste.bump_spice("重辣") == "重辣"


def test_normalize_taste_converges_to_enum():
    """模型给的标签要收敛到固定枚举，否则前端卡片会出现无法统一渲染的字符串。"""
    assert taste.normalize_taste("清淡") == "清淡"
    assert taste.normalize_taste("微辣适中") == "微辣"
    assert taste.normalize_taste("偏清淡") == "清淡"
    assert taste.normalize_taste("不辣") == "清淡"
    assert taste.normalize_taste("") is None


def test_loved_dish_prompt_says_occasionally():
    """提示词要明确说「偶尔一次」，不能说「提高出现频率」。

    模型对具体指令的执行率高于模糊倾向，「提高频率」会被理解成尽量多排。
    """
    lines = taste.profile_to_prompt_lines({"loved_dishes": {"红烧肉": 3}})
    joined = "\n".join(lines)
    assert "偶尔" in joined
    assert "最多出现一次" in joined
    assert "提高出现频率" not in joined


def test_profile_to_prompt_lines_are_actionable():
    """档案转提示词要给可执行指令，不是原始评价的堆砌。"""
    profile = {
        "spice_level": "微辣",
        "loved_dishes": {"红烧肉": 3},
        "banned_dishes": ["香菜拌牛肉"],
        "salty_styles": ["红烧", "卤"],
        "greasy_styles": ["炸"],
    }
    lines = taste.profile_to_prompt_lines(profile)
    joined = "\n".join(lines)
    assert "微辣" in joined
    assert "红烧肉" in joined
    assert "香菜拌牛肉" in joined
    # 要落到「少放盐」，而不是只复述「用户说红烧太咸」
    assert "少放盐" in joined
    assert "减少用油" in joined


def test_profile_to_prompt_lines_empty():
    assert taste.profile_to_prompt_lines(None) == []
    assert taste.profile_to_prompt_lines({}) == []

def test_kept_dish_threshold_excludes_recently_eaten():
    """刚吃过的好评菜不该进「可以再排」的候选。

    阈值压到 1.0 的话，夸过一次的菜会长期占一个名额，把新菜的花样挤掉。
    这里复现 taste_service 的筛选条件：权重必须明显高于普通菜。
    """
    loved = {"红烧肉": 2}

    fresh_weight = taste.dish_weight("红烧肉", loved)
    recent_weight = taste.dish_weight("红烧肉", loved, recently_eaten=["红烧肉"])

    # 没吃过：进候选
    assert fresh_weight > 1.05
    # 刚吃过：不进候选，等隔几天再说
    assert recent_weight < 1.05
