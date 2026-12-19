FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv/backend
# 国内网络访问 pypi.org 经常超时。镜像构建默认走清华源，换网络时用
# --build-arg PIP_INDEX_URL=https://pypi.org/simple 覆盖，不影响运行期。
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
COPY backend/requirements.txt ./
RUN pip install -i ${PIP_INDEX_URL} -r requirements.txt

# 向量检索依赖（torch、sentence-transformers、chromadb）体积大，默认不装，
# 只有要切到 bge 通道时才 build --build-arg INSTALL_VECTOR=true。
# torch 用 CPU 版，避免拖进 2GB+ 的 CUDA 运行时。
# 官方 download.pytorch.org 在部分网络下解析到 download-r2.pytorch.org 后直接
# NameResolutionError，209 MB 轮子下到 32 MB 断流，反复重试也补不齐。默认改走阿里云
# 镜像；它没有 PEP503 索引目录，只能用 --find-links 的平铺列表。换网络时用
# --build-arg TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu 回到官方源。
# 注意 chroma-hnswlib 只发布到 cp312 的预编译轮，python:3.13 下没有轮子，需要
# 临时装 g++ 现编；编完立刻卸载编译器与头文件，避免镜像多出几百 MB 工具链。
ARG INSTALL_VECTOR=false
ARG TORCH_INDEX_URL=https://mirrors.aliyun.com/pytorch-wheels/cpu/
ARG TORCH_VERSION=2.15.0+cpu
COPY backend/requirements-vector.txt ./
RUN if [ "$INSTALL_VECTOR" = "true" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends build-essential \
        && pip install --find-links ${TORCH_INDEX_URL} --extra-index-url ${PIP_INDEX_URL} "torch==${TORCH_VERSION}" \
        && pip install -i ${PIP_INDEX_URL} -r requirements-vector.txt \
        && apt-get purge -y --auto-remove build-essential \
        && rm -rf /var/lib/apt/lists/* ; \
    fi

COPY backend/ ./

RUN groupadd --system appuser \
    && useradd --system --gid appuser --uid 10001 --home-dir /srv/backend --shell /usr/sbin/nologin appuser \
    && mkdir -p /srv/storage/uploads /srv/storage/reports /srv/model_cache /srv/storage/chroma \
    && chown -R appuser:appuser /srv/backend /srv/storage /srv/model_cache

# BGE-M3 权重与 HF 缓存落在挂载卷 /srv/model_cache（宿主机在 E 盘），不写容器可写层，
# 镜像重建不重新下载；HF_ENDPOINT 指向国内镜像避免 huggingface.co 直连超时。
ENV HF_HOME=/srv/model_cache \
    TRANSFORMERS_CACHE=/srv/model_cache \
    SENTENCE_TRANSFORMERS_HOME=/srv/model_cache \
    HF_ENDPOINT=https://hf-mirror.com

# 以非 root 用户运行，降低容器内进程被攻破后的影响面
USER appuser

EXPOSE 8080
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8080"]

