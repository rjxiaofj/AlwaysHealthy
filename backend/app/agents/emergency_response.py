from app.core.config import get_settings

URGENT_TEMPLATE = (
    "**紧急提示：检测到可能需要立即处理的危险情况（{reason}）。**\n\n"
    "- **请立刻拨打急救电话 {phone}**，或由身边人陪同前往最近医院急诊。\n"
    "- 若现在独自一人，**先打开房门**并联系能立刻赶到的亲友。\n"
    "- 等待救援期间**不要自行驾车、不要服用陌生药物、不要先观察等待**。\n\n"
    "本提示不构成诊断，也不能替代急救人员，请优先获得现场医疗救助。"
)

MENTAL_TEMPLATE = (
    "**紧急安全提示：你现在的处境很危险，请立刻寻求现场帮助。**\n\n"
    "- **请立刻拨打急救电话 {phone}**，或拨打 **心理援助热线 12356**。\n"
    "- 若身边有人，**马上告诉对方你现在的状态**，请对方陪在你身边。\n"
    "- 先把可能伤害自己的物品移开，前往有其他人的安全地方。\n\n"
    "平台无法在现场保护你，现在最重要的是让真实的人立刻来到你身边。"
)

SELF_HARM_RULES = {"EM_SUICIDE"}


def render_emergency(hits) -> str:
    settings = get_settings()
    reason = "；".join(hit.message for hit in hits) or "出现高危信号"
    rule_ids = {hit.rule_id for hit in hits}
    if rule_ids & SELF_HARM_RULES:
        return MENTAL_TEMPLATE.format(phone=settings.emergency_phone)
    return URGENT_TEMPLATE.format(reason=reason, phone=settings.emergency_phone)
