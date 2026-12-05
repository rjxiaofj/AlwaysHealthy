"""运行时可变配置：让后台能在不重启的情况下改模型参数并热生效。

为什么单独建这一层：`Settings` 是 `@lru_cache` 缓存、启动时读一次 `.env` 的只读快照。
后台要「在线改 llm_model / llm_api_key / embedding_backend 并立即生效」，得有一个可变的内存态，
再持久化到磁盘让重启后仍生效。持久化不用 `.env`——compose 的 env 注入会覆盖它，改文件也不触发重载；
这里写独立 JSON，由 `load_overrides()` 在启动后覆盖那三个字段。

改 `llm_api_key` / `llm_model` 由 LLMClient 直接读这里的新值；改 `embedding_backend` 则让
retriever 单例重建（关键词 <-> 向量是两套索引，不能混用）。

`embedding_backend` 有一个坑：这个 JSON 只是内存覆盖层，文件留在宿主机的
`backend/runtime_config.json` 并挂进容器。只要哪次运行往这里写了一次值，
它就会一直压过 compose 的 `EMBEDDING_BACKEND`，重建镜像后行为跟着这份陈旧文件走，
而不是跟着 `.env` 走。所以部署环境请把检索通道定在 `.env`，这里的文件保持
不含 `embedding_backend`（删掉这个键即可回落到 `.env`）；后台在线切换仍会写进来，
那是明确的人为操作，可接受。

除了那三个全局字段，本模块还托管「按 Agent 独立模型端点」的覆盖（`agents` 子字典）。
它和 `RUNTIME_KEYS` 是两条独立路径：
- `RUNTIME_KEYS` 只有一个全局模型，`snapshot()` 恒返回三字段，接口契约不变；
- Agent 覆盖走 `agent_override()` / `set_agent()`，只覆盖填了的字段，空字段一律回退全局。
这样管理端能对单个 Agent 配 base_url / 模型名 / key / 温度 / 超时，又不会破坏既有运行时接口。
"""

import importlib.util
import json
import threading
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

# 只允许后台在线改这三个字段，其余配置仍只读，避免把整份 Settings 变成可写面
RUNTIME_KEYS = ("llm_model", "llm_api_key", "embedding_backend")

# 单个 Agent 可独立覆盖的字段。顺序即表单顺序；temperature / timeout 用字符串存，
# 读出来再转型，和全局字段保持同样的「一律字符串落盘」风格。
AGENT_OVERRIDE_FIELDS = ("base_url", "model", "api_key", "temperature", "timeout")

_RUNTIME_FILE = Path(__file__).resolve().parents[2] / "runtime_config.json"
_lock = threading.Lock()
# 标量字段(str) + 一个 "agents" 子字典 {agent_name: {field: str}}，读写都在同一把锁下
_overrides: dict = {}


def vector_deps_available() -> bool:
    """bge 通道要同时有 chromadb 与 sentence_transformers 才能起，镜像默认不装。"""
    return bool(
        importlib.util.find_spec("chromadb")
        and importlib.util.find_spec("sentence_transformers")
    )


def _persist(snapshot: dict) -> None:
    try:
        _RUNTIME_FILE.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("runtime_config.json 写不了，当前进程内仍生效: %s", exc)


def _normalize_agents(raw) -> dict[str, dict[str, str]]:
    """把磁盘上的 agents 子字典洗成干净的结构：只留已知字段、值一律转字符串、空值丢弃。"""
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, dict[str, str]] = {}
    for name, patch in raw.items():
        if not isinstance(patch, dict):
            continue
        fields = {}
        for field in AGENT_OVERRIDE_FIELDS:
            if field in patch and patch[field] is not None and str(patch[field]).strip() != "":
                fields[field] = str(patch[field]).strip()
        if fields:
            clean[str(name)] = fields
    return clean


def _load_from_disk() -> dict:
    if not _RUNTIME_FILE.exists():
        return {}
    try:
        data = json.loads(_RUNTIME_FILE.read_text(encoding="utf-8"))
        result: dict = {k: str(v) for k, v in data.items() if k in RUNTIME_KEYS}
        agents = _normalize_agents(data.get("agents"))
        if agents:
            result["agents"] = agents
        return result
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("runtime_config.json 读不了，按未覆盖处理: %s", exc)
        return {}


def load_overrides() -> None:
    """启动时调用一次，把磁盘上的覆盖值读进内存。

    镜像里没装向量依赖时，曾经写下的 bge 配置会让服务在启动阶段直接崩。
    这里把它当作无效配置剔除并回写，保证后端能起来；管理员可以在补齐依赖后重新切换。
    """
    global _overrides
    with _lock:
        loaded = _load_from_disk()
        if loaded.get("embedding_backend") == "bge" and not vector_deps_available():
            log.warning("runtime_config 中的 bge 依赖缺失，回落到 keyword")
            loaded.pop("embedding_backend", None)
            _overrides = loaded
            _persist(_overrides)
            return
        _overrides = loaded


def get(key: str, fallback: str = "") -> str:
    with _lock:
        value = _overrides.get(key)
        return value if isinstance(value, str) else fallback


def validate_value(key: str, value: str) -> None:
    """先校验再落任何一个字段，避免批量提交时前面写进去、后面报错留下半截配置。"""
    if key not in RUNTIME_KEYS:
        raise ValueError(f"不支持的运行时配置项: {key}")
    if key == "embedding_backend":
        if value not in ("keyword", "bge"):
            raise ValueError("检索通道只能是 keyword 或 bge")
        if value == "bge" and not vector_deps_available():
            raise ValueError("当前镜像没有安装向量检索依赖，不能切换到 bge；请继续使用 keyword，或先按 README 安装 requirements-vector.txt 后重建镜像")


def set_and_persist(key: str, value: str) -> None:
    validate_value(key, value)
    with _lock:
        _overrides[key] = value
        snapshot = dict(_overrides)
    _persist(snapshot)


def snapshot() -> dict[str, str]:
    """返回当前生效的运行时配置。llm_api_key 明文回显给管理员（需求明确要求），
    但不允许把这份快照写进日志或审计。

    只返回三个全局字段——既有的 `GET /admin/runtime` 契约保持不变；
    Agent 覆盖走 `agents_overview()`，不要混进这里。
    """
    settings = get_settings()
    with _lock:
        return {
            "llm_model": _overrides.get("llm_model", settings.llm_model),
            "llm_api_key": _overrides.get("llm_api_key", settings.llm_api_key),
            "embedding_backend": _overrides.get("embedding_backend", settings.embedding_backend),
        }


# --- 按 Agent 独立模型端点 ---------------------------------------------------


def agents_overview() -> dict[str, dict[str, str]]:
    """返回所有 Agent 的原始覆盖（未填的字段就不出现），供管理端表单回填。"""
    with _lock:
        raw = _overrides.get("agents", {})
        return {name: dict(fields) for name, fields in raw.items()}


def agent_override(name: str) -> dict[str, str]:
    """取单个 Agent 的覆盖字段；没有就返回空字典，调用方按字段回退全局。"""
    with _lock:
        raw = _overrides.get("agents", {})
        return dict(raw.get(name, {}))


def validate_agent_patch(patch: dict) -> dict[str, str]:
    """校验并清洗单个 Agent 的覆盖补丁，返回可落盘的结构。

    - 未知字段直接拒，避免把拼错的字段名静默写进配置。
    - 空字符串视为「清除该字段」（回退全局），不保留空值。
    - temperature 必须能转 float 且在 [0, 2]；timeout 必须能转 float 且 > 0。
    """
    if not isinstance(patch, dict):
        raise ValueError("Agent 配置必须是对象")
    clean: dict[str, str] = {}
    for field, value in patch.items():
        if field not in AGENT_OVERRIDE_FIELDS:
            raise ValueError(f"不支持的 Agent 配置项: {field}")
        if value is None:
            continue
        text = str(value).strip()
        if text == "":
            continue
        if field == "temperature":
            try:
                temp = float(text)
            except ValueError:
                raise ValueError("temperature 必须是数字")
            if not (0.0 <= temp <= 2.0):
                raise ValueError("temperature 必须在 0 到 2 之间")
            clean[field] = str(temp)
        elif field == "timeout":
            try:
                timeout = float(text)
            except ValueError:
                raise ValueError("timeout 必须是数字")
            if timeout <= 0:
                raise ValueError("timeout 必须大于 0")
            clean[field] = str(timeout)
        elif field == "base_url":
            if not (text.startswith("http://") or text.startswith("https://")):
                raise ValueError("base_url 必须以 http:// 或 https:// 开头")
            clean[field] = text
        else:  # model / api_key
            clean[field] = text
    return clean


def set_agent(name: str, patch: dict) -> dict[str, str]:
    """整体替换某个 Agent 的覆盖（不是合并）：传什么就是什么，空补丁等于恢复全局。

    先校验再落盘，任一项不合法则整单拒绝，避免留下半截配置。
    """
    clean = validate_agent_patch(patch)
    with _lock:
        agents = dict(_overrides.get("agents", {}))
        if clean:
            agents[name] = clean
        else:
            agents.pop(name, None)
        _overrides["agents"] = agents
        snapshot = dict(_overrides)
    _persist(snapshot)
    return clean
