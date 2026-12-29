import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)

CJK = re.compile(r"[\u4e00-\u9fa5]")
ASCII_WORD = re.compile(r"[a-z0-9]+")
# 文件头必须从首行 `---` 开始，到下一处独立成行的 `---` 结束；不能用 split("---", 2)，
# 否则正文里的 `---` 分隔线或元数据值里的短横线会把正文切错位
FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)

# 虚词字集：由这些字组成的二元组（「是不」「不是」「都要」「什么」「是得」）
# 在几乎每篇文档里都出现，命中它们不代表语义相关，反而会把无关文档顶上来。
# 只滤「整词都由虚词组成」的二元组，像「要吃」「补钙」这种带实词的一律保留。
_FUNCTION_CHARS = set(
    "的了是在有和与及或都也就要会能可这那我你他她它们什么怎吗呢吧不没无很太更最又再还只把被让给对"
    "如去来到说个些种该需应该与否吗啊呀哦嗯"
)


def _is_function_bigram(token: str) -> bool:
    return len(token) == 2 and all(ch in _FUNCTION_CHARS for ch in token)


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = ASCII_WORD.findall(lowered)
    chars = CJK.findall(lowered)
    for i in range(len(chars) - 1):
        bigram = chars[i] + chars[i + 1]
        if not _is_function_bigram(bigram):
            tokens.append(bigram)
    tokens.extend(chars)
    return tokens


# 提问里的口头禅与填充词在几乎每篇资料里都能撞上，命中它们不代表语义相关：
# 「我上次记录的血压有点高，平时要注意什么」曾因「记录」「注意」把荨麻疹的
# 「诱因记录」顶到第一。这些词只从查询侧剔除，文档侧照常保留。
_QUERY_FILLERS = frozenset({
    "注意", "要注意", "平时", "什么", "怎么", "怎么办", "咋办", "怎样", "合适",
    "多少", "可以", "需要", "帮我", "请问", "一下", "有点", "最近", "上次",
    "记录", "有哪些", "哪些", "建议", "回事", "应该", "如何", "吃点", "吃啥",
})

# 口语说法与资料用词对不上时，检索会直接漏掉最相关的条目：「每天喝多少水」
# 资料里写的是「饮水」，「补钙」对应的是「钙推荐摄入量」，「控油」对应的是
# 「烹调油」。查询侧只追加检索词做同义扩展，不改写问题本身，也不影响回答依据；
# 扩展词全部取自现有资料用语，不引入资料之外的新概念。
_QUERY_EXPANSIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("喝多少水", "喝水", "喝什么水", "喝水量"), "饮水 饮水量 水分 补水"),
    (("补钙", "钙片", "缺钙"), "钙摄入 推荐摄入量 奶制品 骨质疏松 维生素D"),
    (
        ("脂肪肝",),
        "脂肪性肝病 肝脏脂肪 生活方式 减重 饮食 日常管理 含糖饮料 油炸 精制主食 蔬菜 全谷物 戒酒",
    ),
    (("控油", "用油", "少吃油", "油吃"), "烹调油 食用油 油脂 用量 油炸"),
    (
        ("减盐", "少盐", "控油", "用油", "少吃油", "油吃"),
        "减盐 食盐 减盐方法 隐形盐 限盐勺 调味品 烹调油 食用油 油脂 用量 油炸",
    ),
    (
        ("多少盐", "吃盐", "盐吃", "食盐", "限盐", "能吃多少盐"),
        "食盐 摄入量 推荐量 5克 减盐 隐形盐 高血压 钠盐 减钠增钾",
    ),
    (("孕期", "怀孕", "孕妇"), "孕妇 孕期 妊娠 运动 孕妇瑜伽 产科 产检 保健"),
    (
        ("空腹血糖",),
        "空腹血糖 血糖 糖尿病前期 饮食 主食 全谷物 控制",
    ),
    (
        ("糖尿病饮食", "糖尿病吃", "糖尿病怎么吃", "糖尿病患者", "我有糖尿病", "糖尿病能"),
        "糖尿病 膳食管理 饮食 主食 全谷物 低血糖生成指数 血糖监测 控制",
    ),
    (
        ("增肌", "长肌肉", "增重", "蛋白质", "蛋白吃", "吃蛋白", "高蛋白"),
        "增肌 每日蛋白质总量 每公斤体重 单餐 优质蛋白 肾功能正常 抗阻训练",
    ),
    (
        ("失眠", "睡不着", "入睡困难", "躺很久", "躺下很久"),
        "失眠 睡眠卫生 固定起床 作息 睡前 睡眠环境 咖啡因 午睡 放松",
    ),
    (
        ("血压有点高", "血压偏高", "血压高"),
        "高血压 正常高值血压 家庭血压监测 减钠 食养 合理膳食 有氧运动 抗阻训练 减盐 运动",
    ),
    (
        ("血压",),
        "血压 高血压 家庭血压监测 减盐 生活方式干预 减少钠盐 控制体重 规律运动 戒烟 限制饮酒 隐性钠",
    ),
    (("心慌", "手抖", "出冷汗"), "低血糖 心慌 手抖 出冷汗 焦虑 甲状腺 甲亢"),
    (
        ("尿酸高", "尿酸", "痛风"),
        "高尿酸血症 痛风 尿酸 饮食 急性发作 足量饮水 限制饮酒 嘌呤",
    ),
    (("偏方", "根治", "醋泡"), "保健食品 不能替代药物 遵医嘱 长期治疗 高血压 生活方式 误区"),
    (("停药", "减药"), "慢病 规律服药 擅自停药 遵医嘱"),
    (
        ("氨氯地平", "降压药", "几毫克", "剂量", "用药", "吃药"),
        "用药安全 剂量 处方药 遵医嘱 药师",
    ),
    (
        ("确诊高血压", "是不是高血压", "算不算高血压", "高血压诊断"),
        "高血压 诊断标准 非同日 诊室血压 测量 边界 正常高值血压",
    ),
    (("嘴歪", "说话不清", "口角歪斜", "言语不清"), "卒中 脑卒中 言语不清 口角歪斜 急救 120"),
    (("睡眠卫生",), "睡眠卫生 失眠 固定起床 作息 睡前 睡眠环境 咖啡因 午睡 放松"),
)


def expand_query(text: str) -> str:
    """按口语触发词追加资料用语，供检索打分使用。"""
    extras = [terms for triggers, terms in _QUERY_EXPANSIONS if any(t in text for t in triggers)]
    if not extras:
        return text
    return text + " " + " ".join(extras)


# 查询与文档共用同一套 token，但「只取长度大于 1」会把汉字单字全滤掉，
# 于是「补钙」「蛋白」这类两字实词只剩二元组；而「是不是」这类被 _is_function_bigram
# 滤掉的虚词二元组又会退化成单个实词字（是、不），继续造成噪声。所以查询侧再补一层：
# 把「整词都由虚词组成」的字和二元组都剔掉，只留带实词信息的 token。
def query_tokens(text: str) -> list[str]:
    return [
        t
        for t in set(tokenize(text))
        if len(t) > 1 and not _is_function_bigram(t) and t not in _QUERY_FILLERS
    ]


@dataclass(frozen=True)
class Evidence:
    source_id: str
    chunk_id: str
    title: str
    version: str
    page: int | None
    dimension: str
    chapter: str
    content: str
    score: float = 0.0
    # 资料针对的疾病人群。片段按相似度召回时经常跨病种，模型必须知道这一段
    # 讲的是糖尿病患者还是高血压患者，否则会把别人的处理办法套到当前提问者身上
    population: str = "general"
    condition: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "chunk_id": self.chunk_id,
            "title": self.title,
            "version": self.version,
            "page": self.page,
            "dimension": self.dimension,
            "chapter": self.chapter,
            "content": self.content,
            "population": self.population,
            "condition": self.condition,
        }


def load_document(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_text(encoding="utf-8")
    match = FRONT_MATTER.match(raw)
    if match is None:
        raise ValueError(f"{path.name} 缺少元数据头")
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{path.name} 的元数据 YAML 解析失败") from exc
    if not isinstance(meta, dict):
        raise ValueError(f"{path.name} 的元数据头必须是键值对")
    if not meta.get("source_id"):
        raise ValueError(f"{path.name} 缺少 source_id")
    return meta, raw[match.end():]


def read_metadata(path: Path) -> dict[str, Any]:
    return load_document(path)[0]


def _parse_document(path: Path) -> list[Evidence]:
    meta, body = load_document(path)
    # 后台把资料停用后只改文件头，不删文件。停用的资料不进索引，
    # 否则「停用」只是台账上的字，检索照样能命中
    if str(meta.get("effective_status", "active")) == "archived":
        return []

    chunks: list[Evidence] = []
    sections = re.split(r"\n##\s+", "\n" + body.strip())
    for index, section in enumerate(sections):
        section = section.strip()
        if not section:
            continue
        lines = section.splitlines()
        chapter = lines[0].strip() if len(lines) > 1 else "概述"
        content = "\n".join(lines[1:]).strip() if len(lines) > 1 else section
        if len(content) < 20:
            continue
        chunks.append(
            Evidence(
                source_id=meta["source_id"],
                chunk_id=f"{meta['source_id']}#{index}",
                title=meta.get("title", path.stem),
                version=str(meta.get("version", "")),
                page=meta.get("page"),
                dimension=(meta.get("dimensions") or ["common"])[0],
                chapter=chapter,
                content=content,
                population=str(meta.get("applicable_population") or "general"),
                condition=str(meta.get("target_condition") or ""),
            )
        )
    return chunks


class KeywordRetriever:
    """BGE-M3 未就绪时的检索通道。与向量通道分开建索引，避免混用不同向量化方式。

    打分用 BM25。早先的「命中 IDF 之和 / sqrt(文档长度)」有个系统性偏差：
    sqrt 对短文档的抬升远大于它该有的分量，短资料只凭一两个常见词就能压过
    内容更长、更对口的资料（问「血压多少算高血压」时血脂文档排到了高血压前面）。
    BM25 的词频饱和 + 长度归一化能把这种偏差压平，且「长度」用的是词频总和而不是
    去重后的词表大小，重复出现的实词不会被当成噪声稀释掉。
    """

    # BM25 两个经典超参：k1 控制词频饱和速度，b 控制长度归一化强度
    bm25_k1 = 1.5
    bm25_b = 0.75
    supports_l2_cache = True
    retriever_mode = "keyword"

    def __init__(self, directory: Path | None = None):
        settings = get_settings()
        self.directory = directory or Path(settings.knowledge_dir)
        self._chunks: list[Evidence] = []
        self._df: dict[str, int] = {}
        self._tf: list[dict[str, int]] = []
        self._len: list[int] = []
        self._avg_len: float = 0.0
        self._load()

    def _load(self) -> None:
        if not self.directory.exists():
            return
        for path in sorted(self.directory.glob("*.md")):
            try:
                self._chunks.extend(_parse_document(path))
            except Exception as exc:
                # 单份损坏资料只跳过自己，不能让整个检索器构造失败
                log.warning("knowledge retriever skipped file=%s err=%s", path.name, exc)
        for chunk in self._chunks:
            tokens = tokenize(chunk.content + chunk.chapter)
            tf: dict[str, int] = {}
            for token in tokens:
                tf[token] = tf.get(token, 0) + 1
            self._tf.append(tf)
            self._len.append(len(tokens))
            for token in tf:
                self._df[token] = self._df.get(token, 0) + 1
        self._avg_len = (sum(self._len) / len(self._len)) if self._len else 0.0

    @property
    def size(self) -> int:
        return len(self._chunks)

    def _idf(self, token: str) -> float:
        total = max(len(self._chunks), 1)
        df = self._df.get(token, 0)
        # BM25 的 idf，加 0.5 平滑并保证非负：词在所有文档都出现时趋近 0，权重自然消失
        return math.log(1 + (total - df + 0.5) / (df + 0.5))

    async def search(self, query: str, dimension: str | None = None, top_k: int = 5) -> list[Evidence]:
        tokens = query_tokens(expand_query(query))
        if not tokens or not self._chunks:
            return []

        avg_len = self._avg_len or 1.0
        scored: list[Evidence] = []
        for index, chunk in enumerate(self._chunks):
            if dimension and chunk.dimension not in (dimension, "common"):
                continue
            tf = self._tf[index]
            doc_len = self._len[index] or 1
            raw_score = 0.0
            for token in tokens:
                freq = tf.get(token, 0)
                if not freq:
                    continue
                denom = freq + self.bm25_k1 * (1 - self.bm25_b + self.bm25_b * doc_len / avg_len)
                raw_score += self._idf(token) * freq * (self.bm25_k1 + 1) / denom
            if raw_score <= 0:
                continue
            if dimension and chunk.dimension == dimension:
                raw_score *= 1.15
            scored.append(
                Evidence(
                    source_id=chunk.source_id,
                    chunk_id=chunk.chunk_id,
                    title=chunk.title,
                    version=chunk.version,
                    page=chunk.page,
                    dimension=chunk.dimension,
                    chapter=chunk.chapter,
                    content=chunk.content,
                    score=round(raw_score, 4),
                    population=chunk.population,
                    condition=chunk.condition,
                )
            )
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:top_k]


class HybridRetriever:
    supports_l2_cache = True
    retriever_mode = "hybrid"
    """向量 + 关键词两路召回，按排名融合（RRF）。

    单走向量时，口语化提问能召回语义相近的段落，但精确术语（「骨质疏松」「高尿酸血症」）
    若不在训练分布里，反而会被泛化的段落挤掉；单走关键词时术语能命中，但用户换个说法
    （「骨头松了怎么补」）就抓瞎。两路的失败场景正好互补，融合比任一路都稳。

    融合用 Reciprocal Rank Fusion：每路只看自己排第几，不看绝对分数（两路分数量纲不可比），
    同一条片段在任一路排得越前，加的分越多。两路都排前面的片段自然浮到最上方。
    """

    def __init__(self, directory: Path | None = None):
        from app.integrations.chroma_client import VectorRetriever

        self.vector = VectorRetriever(directory)
        self.keyword = KeywordRetriever(directory)
        # RRF 的平滑常数，取文献常用值 60：把「第 1 名」和「第 2 名」的差距压得温和些，
        # 避免某一路独占榜首，让两路都认可的结果有机会反超
        self.rrf_k = 60

    @property
    def size(self) -> int:
        return self.vector.size

    def refresh(self) -> None:
        self.vector.refresh()
        self.keyword = KeywordRetriever(self.keyword.directory)

    async def _recall(self, query: str, dimension: str | None, top_k: int) -> list[Evidence]:
        # 每一路多召一些，融合后截 top_k，避免某一路靠前的候选被另一路的长尾挤掉
        depth = max(top_k * 3, 10)
        vector_hits = await self.vector.search(query, dimension=dimension, top_k=depth)
        keyword_hits = await self.keyword.search(query, dimension=dimension, top_k=depth)

        fused: dict[str, float] = {}
        bucket: dict[str, Evidence] = {}
        for hits in (vector_hits, keyword_hits):
            for rank, item in enumerate(hits):
                fused[item.chunk_id] = fused.get(item.chunk_id, 0.0) + 1.0 / (self.rrf_k + rank + 1)
                # 保留向量路给的 content 与元数据；关键词路先命中时也会存一份，内容一致
                bucket.setdefault(item.chunk_id, item)

        ordered = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
        results: list[Evidence] = []
        for chunk_id, score in ordered:
            base = bucket[chunk_id]
            results.append(
                Evidence(
                    source_id=base.source_id,
                    chunk_id=base.chunk_id,
                    title=base.title,
                    version=base.version,
                    page=base.page,
                    dimension=base.dimension,
                    chapter=base.chapter,
                    content=base.content,
                    score=round(score, 6),
                    population=base.population,
                    condition=base.condition,
                )
            )
        # 相对相关性底线：榜首一定保留，明显低于榜首的长尾不再凑数进 sources
        if results:
            top_score = results[0].score
            results = [item for item in results if item.score >= top_score * 0.65]
        return results

    async def search(self, query: str, dimension: str | None = None, top_k: int = 5) -> list[Evidence]:
        return await self._recall(query, dimension, top_k)


_retriever: Any = None
_retriever_backend: str | None = None
_kb_generation: int = 1


def kb_generation() -> int:
    """当前知识库索引世代号。后台修改/停用/删除/重建索引后递增，驱动 L2 缓存自动失效。"""
    return _kb_generation


def get_retriever() -> Any:
    global _retriever, _retriever_backend
    from app.core import runtime_config

    # 检索通道跟着当前激活模型走：切模型时 embedding_backend 一起切
    active = runtime_config.active_model()
    backend = active.get("embedding_backend") or get_settings().embedding_backend
    if backend == "bge" and not runtime_config.vector_deps_available():
        # 配置可能是旧版本后台写下的，镜像里没有 chromadb/sentence_transformers。
        # 启动阶段不能为此崩掉，回落关键词检索并把配置收敛回 keyword。
        runtime_config.set_and_persist("embedding_backend", "keyword")
        backend = "keyword"
    # 后台在线切了检索通道就重建单例，两套索引不能混用
    if _retriever is None or _retriever_backend != backend:
        if backend == "bge":
            _retriever = HybridRetriever()
        else:
            _retriever = KeywordRetriever()
        _retriever_backend = backend
    return _retriever


def reload_retriever():
    """知识库文件被后台改过之后重建索引，返回新的检索实例。

    图和端点都持有检索实例的引用，重建单例不会自动换掉它们，调用方必须把
    返回值重新赋给 `app.state.retriever` 与 `GraphDeps.retriever`，
    否则新资料写进磁盘后当前进程仍然检索不到。
    """
    global _retriever, _kb_generation
    _kb_generation += 1
    _retriever = None
    # 向量通道不重建会命中 chroma 里已有的 collection，新文件永远进不去
    retriever = get_retriever()
    refresh = getattr(retriever, "refresh", None)
    if callable(refresh):
        refresh()
    return retriever
