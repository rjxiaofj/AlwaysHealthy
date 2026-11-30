from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.integrations.llm_client import LLMClient


@dataclass
class GraphDeps:
    session_factory: async_sessionmaker[AsyncSession]
    retriever: Any
    llm: LLMClient
    # 不再单独存一个 use_llm 开关：它是启动时按 .env 拍的快照，后台在线换密钥后
    # 这个布尔还停在旧值。调用方直接用 llm.ready 判断，每秒都是当前状态
