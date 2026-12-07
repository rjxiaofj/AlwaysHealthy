import os
import uuid
from pathlib import Path

# 库文件按绝对路径给，别用相对路径：从仓库根跑 pytest 时 ./test_alwayshealthy.db
# 会落在根目录，而这里的删除语句删的是 backend 下那个，两个路径对不上就等于没清库，
# 上一轮留下的用户名会在下一轮注册时报 409
_DB_FILE = Path(__file__).resolve().parents[1] / "test_alwayshealthy.db"

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_DB_FILE.as_posix()}"
os.environ["CHECKPOINTER"] = "memory"
os.environ["ENV"] = "dev"
os.environ["KNOWLEDGE_DIR"] = str(Path(__file__).resolve().parents[2] / "knowledge")
os.environ["STORAGE_DIR"] = "./test_storage"
os.environ["JWT_SECRET"] = "test-secret-key-that-is-long-enough-for-hs256"

# 本机 backend/.env 里有真实模型密钥（跑演示时填的），不挡住的话整个测试全会真的去调
# DeepSeek：一轮从三十秒变成九分钟、每次烧掉几毛额度，断言还随模型输出飘。CI 上 .env
# 不入库所以密钥本来就是空的，这里显式清掉，两边跑的是同一条「模型不可用」的确定路径
os.environ["LLM_API_KEY"] = ""
# 多模态通道同理：图片识别会打外部豆包接口，测试必须走「未配置」的确定路径，
# 否则每次文档解析用例都真的发一张图去云端，既慢又烧额度、断言还随识别结果飘
os.environ["VISION_API_KEY"] = ""
os.environ["VISION_BASE_URL"] = ""
os.environ["ADMIN_REGISTRATION_CODE"] = ""
os.environ["CORS_ORIGINS"] = "http://localhost:5174,http://127.0.0.1:5174"

# init_models 只建缺失的表，不会给已有表补列。每次测试从空库起，避免模型改了还跑旧结构
if _DB_FILE.exists():
    _DB_FILE.unlink()

import httpx
import pytest
import pytest_asyncio

from app.core import runtime_config
from app.db.session import SessionLocal
from app.main import app


@pytest.fixture(autouse=True)
def _isolate_runtime_config(tmp_path, monkeypatch):
    """运行时配置默认真落 backend/runtime_config.json，而那份文件是挂进容器的。

    测试里调 set_and_persist / set_agent 会真的写它：跑一轮 pytest 就把线上的检索通道
    从 .env 的 bge 改成 keyword，容器重建后悄悄降级，日志里只有 retriever_chunks 变化。
    统一指到临时文件，任何用例都碰不到真实配置。
    """
    monkeypatch.setattr(runtime_config, "_RUNTIME_FILE", tmp_path / "runtime_config.json")
    monkeypatch.setattr(runtime_config, "_overrides", {})


@pytest_asyncio.fixture
async def client():
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield http


@pytest_asyncio.fixture
async def session():
    """直接查库的会话，用于断言审计这类没有查询接口的落库结果。"""
    async with app.router.lifespan_context(app):
        async with SessionLocal() as db:
            yield db


@pytest_asyncio.fixture
async def auth(client):
    username = f"u{uuid.uuid4().hex[:10]}"
    from tests.helpers import register_user

    response = await register_user(client, username)
    data = response.json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}", "username": username}
