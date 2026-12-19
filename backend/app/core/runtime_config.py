"""运行时可变配置：让后台能在不重启的情况下改模型参数并热生效。

为什么单独建这一层：`Settings` 是 `@lru_cache` 缓存、启动时读一次 `.env` 的只读快照。
后台要「在线改模型、切换当前模型并立即生效」，得有一个可变的内存态，
再持久化到磁盘让重启后仍生效。持久化不用 `.env`——compose 的 env 注入会覆盖它，
改文件也不触发重载；这里写独立 JSON，由 `load_overrides()` 在启动后覆盖。

结构（runtime_config.json）：
{
  "models": [
    {"id": "deepseek", "label": "DeepSeek", "model": "deepseek-chat",
     "base_url": "https://api.deepseek.com/v1", "api_key": "sk-...",
     "embedding_backend": "bge", "temperature": "0.4", "timeout": "45"}
  ],
  "active_model_id": "deepseek",
  "agents": {"plan": {"model": "..."}}
}

几条边界：
- `models` 是用户添加的模型卡片，`active_model_id` 指向当前用的那一张。
- 每条模型的 `embedding_backend` 跟着模型走，切模型时检索通道一起切；两套索引不能混用。
- 密钥只服务内部读取，管理端快照会回显原始密钥供核对，但不得写进日志或审计。
- Agent 覆盖仍是独立一层，只覆盖填了的字段，空字段回退当前激活模型。
"""

import importlib.util
import ipaddress
import json
import os
import re
import socket
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

# 单条模型卡片允许出现的字段。顺序即表单顺序；temperature / timeout 用字符串存，
# 读出来再转型，和「一律字符串落盘」的既有风格保持一致。
MODEL_FIELDS = ("label", "model", "base_url", "api_key", "embedding_backend", "temperature", "timeout")

# 单个 Agent 可独立覆盖的字段。空字段一律回退当前激活模型。
AGENT_OVERRIDE_FIELDS = ("base_url", "model", "api_key", "temperature", "timeout")

MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
MODEL_ID_MAX_LENGTH = 64

_EMBEDDING_BACKENDS = ("keyword", "bge", "vector")
# 云元数据地址即使开了私网开关也不允许访问
_METADATA_ADDRESSES = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
}

_RUNTIME_FILE = Path(__file__).resolve().parents[2] / "runtime_config.json"
# 可重入锁：_persist 自身也加锁，load_overrides 等在持锁上下文里调用不会自锁
_lock = threading.RLock()
# {"models": [...], "active_model_id": str, "agents": {name: {field: str}}}
_overrides: dict = {}


def vector_deps_available() -> bool:
    """bge 通道要同时有 chromadb 与 sentence_transformers 才能起，镜像默认不装。"""
    return bool(
        importlib.util.find_spec("chromadb")
        and importlib.util.find_spec("sentence_transformers")
    )


def _persist(snapshot: dict) -> None:
    """原子持久化：先写同目录临时文件再 os.replace，避免并发/中断留下半截 JSON。"""
    payload = json.dumps(snapshot, ensure_ascii=False, indent=2)
    temporary: Path | None = None
    with _lock:
        try:
            fd, name = tempfile.mkstemp(
                dir=str(_RUNTIME_FILE.parent), prefix=f".{_RUNTIME_FILE.stem}.", suffix=".tmp"
            )
            temporary = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            if os.name == "posix":
                try:
                    os.chmod(temporary, 0o600)
                except OSError as exc:
                    log.warning("runtime_config.json 权限设置失败: %s", exc)
            os.replace(temporary, _RUNTIME_FILE)
            temporary = None
        except OSError as exc:
            log.warning("runtime_config.json 写不了，当前进程内仍生效: %s", exc)
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


def _default_model() -> dict[str, str]:
    """把 .env 里的单模型配置折成一张卡片，作为没有任何自定义模型时的兜底。"""
    settings = get_settings()
    return {
        "id": "default",
        "label": settings.llm_model or "默认模型",
        "model": settings.llm_model,
        "base_url": (settings.llm_base_url or "").rstrip("/"),
        "api_key": settings.llm_api_key or "",
        "embedding_backend": settings.embedding_backend or "keyword",
        "temperature": "0.3",
        "timeout": str(settings.llm_timeout_seconds or 45),
    }


def _normalize_model(raw: dict, index: int) -> dict[str, str] | None:
    """把一张模型卡片洗成干净结构：只留已知字段、值一律字符串、空值丢弃。"""
    if not isinstance(raw, dict):
        return None
    fields: dict[str, str] = {}
    for field in MODEL_FIELDS:
        value = raw.get(field)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            fields[field] = text
    if not fields.get("model"):
        return None
    fields["id"] = str(raw.get("id") or f"model-{index}")
    fields.setdefault("label", fields["model"])
    return fields


def _normalize_agents(raw) -> dict[str, dict[str, str]]:
    """把磁盘上的 agents 子字典洗成干净结构：只留已知字段、值一律字符串、空值丢弃。"""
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
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("runtime_config.json 读不了，按未覆盖处理: %s", exc)
        return {}

    result: dict = {}
    models: list[dict[str, str]] = []
    raw_models = data.get("models")
    if isinstance(raw_models, list):
        for index, item in enumerate(raw_models):
            normalized = _normalize_model(item, index)
            if normalized:
                models.append(normalized)
    if models:
        result["models"] = models
        active = data.get("active_model_id")
        ids = {item["id"] for item in models}
        result["active_model_id"] = active if active in ids else models[0]["id"]
    agents = _normalize_agents(data.get("agents"))
    if agents:
        result["agents"] = agents
    return result


def load_overrides() -> None:
    """启动时调用一次，把磁盘上的覆盖值读进内存。

    镜像里没装向量依赖时，曾经写下的 bge 配置会让服务在启动阶段直接崩。
    这里把该模型的检索通道改成 keyword 并回写，保证后端能起来；
    管理员可以在补齐依赖后重新切回 bge。
    """
    global _overrides
    with _lock:
        loaded = _load_from_disk()
        models = loaded.get("models") or []
        changed = False
        for item in models:
            if item.get("embedding_backend") == "bge" and not vector_deps_available():
                log.warning("runtime_config 中的 bge 依赖缺失，模型 %s 回落到 keyword", item["id"])
                item["embedding_backend"] = "keyword"
                changed = True
        if loaded.get("embedding_backend") == "bge" and not vector_deps_available():
            loaded.pop("embedding_backend", None)
            changed = True
        _overrides = loaded
        if changed:
            _persist(_overrides)


# --- 模型卡片 ---------------------------------------------------------------


def list_models() -> list[dict[str, str]]:
    """返回全部模型卡片。没有任何自定义模型时给一张由 .env 折成的默认卡片。"""
    with _lock:
        models = _overrides.get("models")
        if models:
            return [dict(item) for item in models]
    return [_default_model()]


def active_model() -> dict[str, str]:
    """当前激活的模型卡片。active_model_id 指向不存在时退回第一张。"""
    models = list_models()
    with _lock:
        wanted = _overrides.get("active_model_id")
    for item in models:
        if item["id"] == wanted:
            return dict(item)
    return dict(models[0])


def active_model_id() -> str:
    return active_model()["id"]


def _allow_private_base_url() -> bool:
    return os.environ.get("ALLOW_PRIVATE_LLM_BASE_URL", "").strip().lower() == "true"


def _check_ip_address(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool) -> None:
    candidates = [ip]
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        candidates.append(ip.ipv4_mapped)
    for candidate in candidates:
        if candidate in _METADATA_ADDRESSES:
            raise ValueError("base_url 不能指向云元数据地址")
        if candidate.is_unspecified or candidate.is_multicast or candidate.is_reserved:
            raise ValueError("base_url 不能指向保留或组播地址")
        if (
            candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_private
            or not candidate.is_global
        ) and not allow_private:
            raise ValueError("base_url 不能指向本机或内网地址")


def _validate_base_url(url: str) -> str:
    """限制模型端点协议与目标地址，挡住内网探测与云元数据 SSRF。"""
    text = str(url or "").strip()
    if not text.lower().startswith(("http://", "https://")):
        raise ValueError("base_url 必须以 http:// 或 https:// 开头")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f for ch in text):
        raise ValueError("base_url 不能包含空白或控制字符")
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise ValueError("base_url 格式不合法") from exc
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError("base_url 必须以 http:// 或 https:// 开头并包含主机名")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("base_url 不能包含用户信息")
    host = (parts.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise ValueError("base_url 缺少主机名")

    allow_private = _allow_private_base_url()
    raw_host = host.split("%")[0]
    try:
        literal = ipaddress.ip_address(raw_host)
    except ValueError:
        literal = None
    if literal is not None:
        _check_ip_address(literal, allow_private=allow_private)
        return text

    if (
        re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", host)
        or host.replace(".", "").isdigit()
    ):
        raise ValueError("base_url 主机名格式不合法")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        if not allow_private:
            raise ValueError("base_url 不能指向本机或内网域名")
        return text

    # 域名解析出的每个地址同样要过安全检查，防止 public 域名解析到回环或内网
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        infos = []
    seen: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        try:
            resolved = ipaddress.ip_address(str(sockaddr[0]).split("%")[0])
        except ValueError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        _check_ip_address(resolved, allow_private=allow_private)
    return text


def _validate_model_id(model_id: str) -> str:
    text = str(model_id or "").strip()
    if not text:
        raise ValueError("模型 id 不能为空")
    if len(text) > MODEL_ID_MAX_LENGTH or not MODEL_ID_PATTERN.fullmatch(text) or text in (".", ".."):
        raise ValueError("模型 id 只能由字母、数字、点、下划线、短横线组成，1 到 64 位")
    return text


def validate_model_patch(patch: dict) -> dict[str, str]:
    """校验并清洗一张模型卡片。

    - 未知字段直接拒，避免把拼错的字段名静默写进配置。
    - 空字符串视为「不填」，不落空值。
    - temperature 必须能转 float 且在 [0, 2]；timeout 必须能转 float 且 > 0。
    - base_url 必须以 http:// 或 https:// 开头。
    - embedding_backend 只能是 keyword / bge / vector。
    """
    if not isinstance(patch, dict):
        raise ValueError("模型配置必须是对象")
    clean: dict[str, str] = {}
    for field, value in patch.items():
        if field in ("id",):
            continue
        if field not in MODEL_FIELDS:
            raise ValueError(f"不支持的模型配置项: {field}")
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
            clean[field] = _validate_base_url(text).rstrip("/")
        elif field == "embedding_backend":
            if text not in _EMBEDDING_BACKENDS:
                raise ValueError("embedding_backend 只能是 keyword / bge / vector")
            if text in ("bge", "vector") and not vector_deps_available():
                raise ValueError("当前镜像没有安装向量检索依赖，不能切到向量通道")
            clean[field] = text
        else:
            clean[field] = text
    if "model" in clean and not clean["model"]:
        raise ValueError("模型名不能为空")
    return clean


def create_model(patch: dict) -> dict[str, str]:
    """新增一张模型卡片。id 由调用方给或按序号生成；第一张自动设为激活。"""
    clean = validate_model_patch(patch)
    if not clean.get("model"):
        raise ValueError("模型名不能为空")
    with _lock:
        models = list(_overrides.get("models") or [_default_model()])
        if "id" in patch and patch.get("id") is not None:
            model_id = _validate_model_id(str(patch["id"]))
            if any(item["id"] == model_id for item in models):
                raise ValueError(f"模型 {model_id} 已存在")
        else:
            model_id = _next_model_id(models)
        clean["id"] = model_id
        models.append(clean)
        _overrides["models"] = models
        if not _overrides.get("active_model_id"):
            _overrides["active_model_id"] = model_id
        _persist(dict(_overrides))
    return clean


def update_model(model_id: str, patch: dict) -> dict[str, str]:
    """改一张模型卡片。只覆盖传了的字段，不整卡替换。"""
    model_id = _validate_model_id(model_id)
    clean = validate_model_patch(patch)
    with _lock:
        models = [_default_model()] if not _overrides.get("models") else list(_overrides["models"])
        target = next((item for item in models if item["id"] == model_id), None)
        if target is None:
            raise ValueError("模型不存在")
        target.update(clean)
        _overrides["models"] = models
        _persist(dict(_overrides))
    return target


def delete_model(model_id: str) -> str:
    """删一张模型卡片。删的是当前激活模型时，激活位顺延到剩下的第一张。"""
    with _lock:
        models = list(_overrides.get("models") or [])
        target = next((item for item in models if item["id"] == model_id), None)
        if target is None:
            raise ValueError("模型不存在")
        models = [item for item in models if item["id"] != model_id]
        _overrides["models"] = models
        if _overrides.get("active_model_id") == model_id:
            _overrides["active_model_id"] = models[0]["id"] if models else ""
        _persist(dict(_overrides))
    return model_id


def activate_model(model_id: str) -> dict[str, str]:
    """切换当前使用的模型。"""
    with _lock:
        models = list(_overrides.get("models") or [])
        target = next((item for item in models if item["id"] == model_id), None)
        if target is None:
            raise ValueError("模型不存在")
        _overrides["active_model_id"] = model_id
        _persist(dict(_overrides))
    return target


def _next_model_id(models: list[dict[str, str]]) -> str:
    used = {item["id"] for item in models}
    index = len(models) + 1
    while f"model-{index}" in used:
        index += 1
    return f"model-{index}"


def set_and_persist(key: str, value: str) -> None:
    """兼容旧调用：把字段写进当前激活模型。

    检索通道缺失向量依赖时，retriever 会调用这里把 bge 收敛成 keyword。
    单模型时代的 llm_model / llm_api_key 也一并映射到激活模型。
    """
    field = "model" if key == "llm_model" else key
    if field not in MODEL_FIELDS:
        raise ValueError(f"不支持的运行时配置项: {key}")
    update_model(active_model_id(), {field: value})


def validate_value(key: str, value: str) -> None:
    """兼容旧调用：按模型卡片口径校验单字段。"""
    field = "model" if key == "llm_model" else key
    validate_model_patch({field: value})


# --- 读取接口（供 LLMClient / retriever 使用） --------------------------------


def get(key: str, fallback: str = "") -> str:
    """读全局标量。目前只用于 embedding_backend 这类兼容读取。"""
    with _lock:
        value = _overrides.get(key)
        if isinstance(value, str):
            return value
    return fallback


def get_secret(key: str, fallback: str = "") -> str:
    """密钥类配置只服务内部调用：激活模型有 key 就用它，否则回环境变量。"""
    model = active_model()
    if key == "llm_api_key" and model.get("api_key"):
        return model["api_key"]
    with _lock:
        value = _overrides.get(key)
    if isinstance(value, str) and value:
        return value
    settings = get_settings()
    fallback_value = getattr(settings, key, fallback)
    return fallback_value if isinstance(fallback_value, str) else fallback


def snapshot() -> dict:
    """当前生效配置，供管理端回显。

    管理端要能看到原始密钥才能核对配置，所以这里回传 api_key 明文；
    文件本身在 .gitignore 里，不进版本库。其它接口（health 等）不得转述该字段。
    """
    models = list_models()
    active = active_model()
    public_models = []
    for item in models:
        row = dict(item)
        row["api_key_configured"] = bool(item.get("api_key"))
        public_models.append(row)
    return {
        "llm_model": active.get("model", ""),
        "llm_api_key": active.get("api_key", ""),
        "llm_api_key_configured": bool(active.get("api_key")),
        "embedding_backend": active.get("embedding_backend", "keyword"),
        "models": public_models,
        "active_model_id": active["id"],
    }


# --- 按 Agent 独立模型端点 ---------------------------------------------------


def agents_overview() -> dict[str, dict[str, str]]:
    """返回所有 Agent 的原始覆盖（未填的字段就不出现），供管理端表单回填。"""
    with _lock:
        raw = _overrides.get("agents", {})
        return {name: dict(fields) for name, fields in raw.items()}


def agent_override(name: str) -> dict[str, str]:
    """取单个 Agent 的覆盖字段；没有就返回空字典，调用方按字段回退激活模型。"""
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
            clean[field] = _validate_base_url(text).rstrip("/")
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
        _persist(dict(_overrides))
    return clean