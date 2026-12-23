# Сервер cadv компании: сайт, git-хранилище проектов, выгрузка моделей в STEP/3D.
# Если Docker Hub недоступен, deploy/install.sh сам берёт образ с зеркала (CADV_BASE в .env).
ARG BASE=python:3.12-slim
FROM ${BASE}

RUN apt-get update && apt-get install -y --no-install-recommends \
        git libgl1 libglib2.0-0 libxrender1 libxext6 libsm6 libfontconfig1 \
    && rm -rf /var/lib/apt/lists/*

ARG PIP_INDEX_URL=https://pypi.org/simple
WORKDIR /src
COPY . .
# Пакет для сервера + колесо, которое сервер раздаёт сотрудникам (команда установки берёт его отсюда).
RUN export PIP_RETRIES=10 \
    && pip install --no-cache-dir . \
    && pip wheel --no-deps --no-cache-dir -w /opt/cadv-dist . \
    && rm -rf /src
# Программу cadv для Windows и macOS сервер сам докачивает из выпуска app-latest в /data/app (cadv/server/appdist.py)

ENV CADV_DATA=/data \
    CADV_DIST=/opt/cadv-dist \
    CADV_PORT=8000 \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000
WORKDIR /data
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/meta')"
CMD ["cadv", "server"]
