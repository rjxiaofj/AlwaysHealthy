from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-secret-change-before-demo"
_DEFAULT_PLACEHOLDER_SECRETS = (DEV_JWT_SECRET, "change-this-before-demo")
_PLACEHOLDER_SECRET_PREFIXES = ("dev-secret", "change-this")
_PUBLIC_ADMIN_CODE = "alwayshealthy-admin"


class Settings(BaseSettings):
    app_name: str = "AlwaysHealthy"
    env: str = "dev"
    # 兼容部分部署脚本只写了 APP_ENV 的情况；ENV 显式给出时仍以 ENV 为准
    app_env: str | None = None
    api_prefix: str = "/api/v1"
    # 同源部署不需要 CORS；前端独立部署时在这里列明它的源，不能用 * 代替白名单。
    # 本地开发 5175/5176，Docker 部署 8087/8088，均放行
    cors_origins: str = (
        "http://localhost:5175,http://127.0.0.1:5175,"
        "http://localhost:5176,http://127.0.0.1:5176,"
        "http://localhost:8087,http://127.0.0.1:8087,"
        "http://localhost:8088,http://127.0.0.1:8088"
    )

    database_url: str = "postgresql+asyncpg://alwayshealthy:alwayshealthy@localhost:5432/alwayshealthy"
    db_echo: bool = False

    # memory 用于本地开发与测试，postgres 用于演示部署
    checkpointer: str = "memory"

    jwt_secret: str = DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 14

    # 留空则不开放管理员自助注册。演示时给一个值并写进 deployment/.env，
    # 生产部署务必换成不易猜的值：拿到它就能建出 admin 账号
    admin_registration_code: str = ""

    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_timeout_seconds: float = 45.0

    # 多模态云模型：图片、扫描件的文字识别走这里。DeepSeek 文本模型读不了图，
    # 所以这条通道独立配置。留空则图片类文件只保存不识别，不假装读过。
    # base_url 需是 OpenAI 兼容的多模态接口（如通义 qwen-vl、GLM-4V 的兼容端点）
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_model: str = "qwen-vl-max"
    vision_timeout_seconds: float = 90.0
    # 一次工作流的总预算。前端另有 180 秒兜底，这条必须更短：先由后端自己收口，
    # 才能把 run 标成 failed；反过来是前端先断连、后端还在算，状态停在 running
    workflow_timeout_seconds: float = 150.0
    # 按运行类型分档：评估/调整计划是 collect→assess→plan→report 长链，多轮 LLM 调用，
    # 给足预算；咨询/打卡/查报告是单节点短链，几十秒就该结束，压短些能更早止损。
    # workflow_timeout_seconds 仍作为兜底默认，两档都未命中时用它。
    workflow_timeout_long: float = 150.0
    workflow_timeout_short: float = 60.0

    # keyword 走本地关键词检索，bge 走 BGE-M3 + Chroma。
    # 产品要求检索默认用 BGE-M3 + Chroma，所以默认值设为 bge；
    # 镜像没装向量依赖时 get_retriever() 会自动回落 keyword 并收敛配置，不会崩。
    embedding_backend: str = "bge"
    bge_model_path: str = "BAAI/bge-m3"
    # 本地 Ollama Embedding（量化版 BGE-M3），配置后优先于进程内 sentence-transformers
    ollama_embed_base_url: str = "http://127.0.0.1:11434"
    ollama_embed_model: str = "modelscope.cn/Embedding-GGUF/bge-m3-Q4_K_M-GGUF:latest"
    ollama_embed_timeout_seconds: float = 10.0
    # L2 本地语义意图分类开关与双门槛（复用进程级 BGE-M3 单例或本地 Ollama）
    intent_local_enabled: bool = True
    intent_local_min_similarity: float = 0.58
    intent_local_threshold: float = 0.65
    intent_local_write_threshold: float = 0.78
    # 前置防抖合并窗口（0ms 表示同锁即时合并缓冲碎片，不阻塞同步/SSE 请求）
    intent_debounce_window_ms: int = 0
    # L2 公共静态科普语义缓存与单主题高置信混合检索快速拦截（仅限无个人档案耦合的通用问句）
    intent_l2_cache_enabled: bool = True
    intent_l2_cache_threshold: float = 0.88
    intent_l2_cache_ttl_seconds: int = 1800
    intent_l2_fast_consult_enabled: bool = True
    intent_l2_fast_bm25_score: float = 9.0
    intent_l2_fast_rrf_score: float = 0.031
    chroma_dir: str = "storage/chroma"
    knowledge_dir: str = "knowledge"

    storage_dir: str = "storage"
    upload_max_mb: int = 10
    emergency_phone: str = "120"
    graph_concurrency: int = 4

    # 华为 Health Kit 云侧接入。只读取已审批的基础步数；心率/睡眠是高阶权限，
    # 个人开发者拿不到，未配置或未审批时不请求，也不生成演示绑定。
    huawei_client_id: str = ""
    huawei_client_secret: str = ""
    huawei_redirect_uri: str = "http://127.0.0.1:8089/api/v1/wearables/huawei/callback"
    huawei_frontend_redirect: str = "http://127.0.0.1:8087/profile"
    huawei_oauth_authorize_url: str = "https://oauth-login.cloud.huawei.com/oauth2/v3/authorize"
    huawei_oauth_token_url: str = "https://oauth-login.cloud.huawei.com/oauth2/v3/token"
    huawei_api_base: str = "https://health-api.cloud.huawei.com"
    huawei_scope: str = "https://www.huawei.com/healthkit/step.read"
    # 部分网络环境下 Health Kit 接口要求带上这枚 WAF Cookie，留空表示不发送
    huawei_waf_cookie: str = ""
    huawei_sync_days: int = 7
    huawei_timeout_seconds: float = 20.0

    # 小米运动健康云。通道骨架已留，客户端未实现；配置缺失时前端隐藏入口。
    # 企业审核通过前不请求、不展示、不伪造数据
    xiaomi_client_id: str = ""
    xiaomi_client_secret: str = ""
    xiaomi_redirect_uri: str = "http://127.0.0.1:8089/api/v1/wearables/xiaomi/callback"
    xiaomi_frontend_redirect: str = "http://127.0.0.1:8087/trends"
    xiaomi_api_base: str = ""
    xiaomi_scope: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def huawei_configured(self) -> bool:
        return bool(self.huawei_client_id and self.huawei_client_secret and self.huawei_redirect_uri)

    @property
    def xiaomi_configured(self) -> bool:
        return bool(self.xiaomi_client_id and self.xiaomi_client_secret and self.xiaomi_api_base)

    @property
    def normalized_env(self) -> str:
        # ENV 显式配置时优先；否则回落到 APP_ENV，再统一成小写去空白
        if "env" in self.model_fields_set and (self.env or "").strip():
            raw = self.env
        elif "app_env" in self.model_fields_set and self.app_env:
            raw = self.app_env
        else:
            raw = self.env
        return (raw or "").strip().lower()

    @property
    def is_production(self) -> bool:
        return self.normalized_env in ("prod", "production")

    @model_validator(mode="after")
    def _validate_security_settings(self) -> "Settings":
        self._validate_cors_origins()
        self._enforce_prod_security()
        return self

    def _validate_cors_origins(self) -> None:
        # 允许列表里混进 * 等于对全网放开跨域；非法来源在启动时就拒绝，别等到运行期
        for origin in self.cors_origin_list:
            if "*" in origin:
                raise ValueError("CORS_ORIGINS 不允许使用通配符 *")
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
                or parsed.path not in ("", "/")
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
            ):
                raise ValueError(f"CORS_ORIGINS 含非法来源：{origin}")

    def _enforce_prod_security(self) -> None:
        # 默认密钥是公开的，prod 下留着等于谁都能签出合法令牌
        if not self.is_production:
            # 开发环境模板把 JWT_SECRET 留空时回落到内置开发密钥，避免空字符串签名
            if not (self.jwt_secret or "").strip():
                self.jwt_secret = DEV_JWT_SECRET
            return
        secret = (self.jwt_secret or "").strip()
        if (
            not secret
            or secret in _DEFAULT_PLACEHOLDER_SECRETS
            or secret.startswith(_PLACEHOLDER_SECRET_PREFIXES)
            or len(secret.encode("utf-8")) < 32
        ):
            raise ValueError("env=prod 时必须显式设置至少 32 字节的随机 JWT_SECRET，禁止使用默认或占位密钥")
        if (self.admin_registration_code or "").strip() == _PUBLIC_ADMIN_CODE:
            raise ValueError("env=prod 时禁止使用公开的管理员邀请码 alwayshealthy-admin")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def upload_max_bytes(self) -> int:
        return self.upload_max_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
