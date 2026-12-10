import secrets
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFound
from app.db.models import Conversation, ConversationMessage
from app.repositories import chat as repo

DEFAULT_TITLE = "新的健康对话"


async def create(session: AsyncSession, user_id: UUID, title: str | None) -> Conversation:
    conversation = Conversation(
        user_id=user_id,
        thread_id=f"th_{secrets.token_hex(12)}",
        title=title or DEFAULT_TITLE,
    )
    session.add(conversation)
    await session.commit()
    return conversation


def _derive_title(text: str, max_len: int = 20) -> str:
    """从用户第一句话里截一个像样的会话标题。

    去掉换行与多余空白，取第一个句子，超长就截断加省略号。用户第一句往往就是
    「最近总是失眠怎么办」这种问题本身，直接拿来做标题比「新的健康对话」有用得多。
    """
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    # 只在第一个句读处截断，避免标题里塞进整段描述
    for sep in ("。", "！", "？", "!", "?", "\n", "；", ";"):
        idx = cleaned.find(sep)
        if 0 < idx <= max_len:
            return cleaned[:idx]
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len] + "…"


async def ensure_auto_title(
    session: AsyncSession, conversation: Conversation, first_text: str
) -> str | None:
    """会话标题还是默认值时，用用户第一句话命名一次；已有自定义标题则不动。

    返回新标题（没改则返回 None）。只改一次：标题一旦落定就不覆写，避免用户改过的标题
    在下一轮被冲掉。
    """
    if conversation.title and conversation.title != DEFAULT_TITLE:
        return None
    derived = _derive_title(first_text)
    if not derived:
        return None
    conversation.title = derived
    session.add(conversation)
    return derived


async def list_conversations(session: AsyncSession, user_id: UUID) -> list[dict]:
    rows = await repo.conversations_of(session, user_id)
    payload = []
    for row in rows:
        # 多取几条再跳过 confirm：确认卡的文案（「计划需要你确认后才会生效」）
        # 不是用户看到的对话内容，拿它当预览等于把系统提示当成聊天记录
        recent = await repo.last_messages(session, row.id, 6)
        visible = [item for item in recent if item.message_type != "confirm"]
        preview = visible[-1] if visible else (recent[-1] if recent else None)
        payload.append(
            {
                "id": row.id,
                "title": row.title,
                "status": row.status,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
                "last_message": preview.content[:60] if preview else None,
            }
        )
    return payload


async def get_conversation(session: AsyncSession, user_id: UUID, conversation_id: UUID) -> Conversation:
    conversation = await repo.conversation_of(session, user_id, conversation_id)
    if conversation is None:
        raise NotFound("会话不存在")
    return conversation


async def delete_conversation(session: AsyncSession, user_id: UUID, conversation_id: UUID) -> str:
    """删除单个会话，返回它的 thread_id 供调用方清理 checkpointer 断点。

    消息与运行记录靠外键 ondelete=CASCADE 一起删。断点不在业务库里（由 checkpointer
    自己管），删掉会话后那些断点就成了孤儿，交给上层尽力清理。
    """
    conversation = await get_conversation(session, user_id, conversation_id)
    thread_id = conversation.thread_id
    await session.delete(conversation)
    await session.commit()
    return thread_id


async def clear_conversations(session: AsyncSession, user_id: UUID) -> list[str]:
    """清空当前用户的全部会话，只动自己的数据。返回被删会话的 thread_id 列表。"""
    rows = await repo.conversations_of(session, user_id)
    thread_ids = [row.thread_id for row in rows]
    for row in rows:
        await session.delete(row)
    await session.commit()
    return thread_ids



async def messages(session: AsyncSession, user_id: UUID, conversation_id: UUID) -> list[dict]:
    await get_conversation(session, user_id, conversation_id)
    rows = await repo.messages_of(session, conversation_id, 200)
    return [
        {
            "id": row.id,
            "role": row.role,
            "content": row.content,
            "message_type": row.message_type,
            "meta": row.meta,
            "created_at": row.created_at,
        }
        for row in rows
    ]


async def add_message(
    session: AsyncSession,
    conversation: Conversation,
    role: str,
    content: str,
    message_type: str = "text",
    meta: dict | None = None,
) -> ConversationMessage:
    message = ConversationMessage(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
        role=role,
        content=content,
        message_type=message_type,
        meta=meta or {},
    )
    session.add(message)
    await session.flush()
    return message
