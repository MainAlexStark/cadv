# Сервер cadv компании: сайт, git-хранилище проектов, выгрузка моделей в STEP/3D.
# Если Docker Hub недоступен: docker compose build --build-arg BASE=mirror.gcr.io/library/python:3.12-slim
ARG BASE=python:3.12-slim
FROM ${BASE}

RUN apt-get update && apt-get install -y --no-install-recommends \
        git libgl1 libglib2.0-0 libxrender1 libxext6 libsm6 libfontconfig1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY . .
# Пакет для сервера + колесо, которое сервер раздаёт сотрудникам (команда установки берёт его отсюда).
RUN pip install --no-cache-dir . \
    && pip wheel --no-deps --no-cache-dir -w /opt/cadv-dist . \
    && rm -rf /src
# Программа cadv для Windows и macOS (собирается в GitHub Actions): кладём в образ, чтобы сотрудники
# скачивали её с сервера компании. Нет связи с GitHub — сайт сам отправит туда за файлом.
ARG APP_RELEASE=https://github.com/MainAlexStark/cadv/releases/download/app-latest
RUN mkdir -p /opt/cadv-dist/app && python -c "import sys, os, urllib.request as u; \
[(lambda n: (u.urlretrieve(sys.argv[1] + '/' + n, '/tmp/' + n), os.replace('/tmp/' + n, '/opt/cadv-dist/app/' + n), print('программа cadv:', n)))(n) \
 for n in ('cadv-setup-windows.exe', 'cadv-macos.dmg')]" "$APP_RELEASE" || echo "программа cadv не скачана — сайт отдаст её с GitHub"

ENV CADV_DATA=/data \
    CADV_DIST=/opt/cadv-dist \
    CADV_PORT=8000 \
    PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8000
WORKDIR /data
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/meta')"
CMD ["cadv", "server"]
