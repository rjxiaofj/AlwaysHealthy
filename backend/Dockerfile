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

COPY backend/ ./

RUN mkdir -p /srv/storage/uploads /srv/storage/reports /srv/model_cache

EXPOSE 8080
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8080"]
