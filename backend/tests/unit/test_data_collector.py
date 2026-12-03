from app.agents import data_collector
from app.agents.profile_validator import validate


def test_extract_basic_fields():
    text = "我今年39岁，男，身高175，体重88公斤，血压150/95"
    found = data_collector.extract(text)
    assert found["age"] == 39
    assert found["sex"] == "male"
    assert found["height_cm"] == 175
    assert found["weight_kg"] == 88
    assert found["systolic_bp"] == 150
    assert found["diastolic_bp"] == 95


def test_extract_jin_converted_to_kg():
    found = data_collector.extract("体重140斤")
    assert found["weight_kg"] == 70


def test_extract_lifestyle_flags():
    found = data_collector.extract("每周运动1天，久坐9小时，口味重，吸烟")
    assert found["exercise_days"] == 1
    assert found["sedentary_hours"] == 9
    assert found["salt_intake_high"] is True
    assert found["smoking_status"] == "current"


def test_negation_kept():
    found = data_collector.extract("不吸烟，不喝酒")
    assert found["smoking_status"] == "never"
    assert found["drinking_frequency"] == "never"


def test_bmi_computed_on_merge():
    merged = data_collector.merge_into({}, {"height_cm": 175.0, "weight_kg": 88.0})
    assert merged["bmi"] == 28.7


def test_follow_up_skips_known_fields():
    questions = data_collector.follow_up_questions({"age": 30, "sex": "male", "height_cm": 170, "weight_kg": 60})
    assert all("年龄" not in item for item in questions)


def test_validator_rejects_minor():
    result = validate({"age": 16})
    assert result["ok"] is False
    assert any("18 岁" in item for item in result["errors"])


def test_validator_rejects_reversed_bp():
    result = validate({"age": 30, "systolic_bp": 80, "diastolic_bp": 120})
    assert result["ok"] is False


def test_validator_flags_unconfirmed_fasting():
    result = validate({"age": 30, "fasting_glucose": 5.6})
    assert result["ok"] is True
    assert any("空腹" in item for item in result["warnings"])


# ---------------------------- 过敏源抽取 ----------------------------

def test_allergen_add_simple():
    assert data_collector.extract_allergens("我对花生过敏") == {"add": ["花生"], "remove": []}


def test_allergen_add_with_adverb():
    assert data_collector.extract_allergens("我吃海鲜会过敏")["add"] == ["海鲜"]


def test_allergen_add_multiple():
    result = data_collector.extract_allergens("我对牛奶过敏，花生也过敏")
    assert result["add"] == ["牛奶", "花生"]
    assert result["remove"] == []


def test_allergen_add_list_with_conjunction():
    result = data_collector.extract_allergens("我对花生、牛奶和鸡蛋都过敏")
    assert result["add"] == ["花生", "牛奶", "鸡蛋"]


def test_allergen_remove_explicit():
    result = data_collector.extract_allergens("我现在对花生不过敏了")
    assert result["remove"] == ["花生"]
    assert result["add"] == []


def test_allergen_remove_cross_word():
    # 「不再」和名称之间隔着「对」
    assert data_collector.extract_allergens("我不再对虾过敏了")["remove"] == ["虾"]


def test_allergen_same_sentence_remove_wins():
    # 同句里先说过敏、后说不过敏，以最终态（移除）为准，且不应同时 add
    result = data_collector.extract_allergens("我对花生过敏，现在不过敏了")
    assert result == {"add": [], "remove": ["花生"]}


def test_allergen_noise_only_produces_nothing():
    for text in ("我不过敏了", "我什么都不过敏", "我不过敏"):
        assert data_collector.extract_allergens(text) == {"add": [], "remove": []}


def test_allergen_mitigation_not_removal():
    # 「不太过敏」是减轻不是痊愈，不当成移除
    assert data_collector.extract_allergens("我对花生不太过敏") == {"add": [], "remove": []}


def test_allergen_no_trailing_particle_in_name():
    result = data_collector.extract_allergens("牛奶和花生我都过敏")
    assert result["add"] == ["牛奶", "花生"]


def test_allergen_ignores_colloquial_noise_before_name():
    result = data_collector.extract_allergens("我碰了芒果以后皮肤痒，好像芒果过敏")
    assert result["add"] == ["芒果"]
