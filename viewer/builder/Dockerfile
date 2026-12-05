# Сборщик сайтов проектов: cadv + build123d. Запускается хуком git-репозитория
# проекта после push (viewer/hooks/cadv-build-site), сам по себе не работает.
# Контекст сборки — корень репозитория cadv (см. docker-compose.yaml).
# bookworm, а не плавающий slim: в trixie libglib2.0-0 переименован (t64), и сборка
# сломалась бы при выходе нового Debian без единой правки у нас.
FROM python:3.12-slim-bookworm

# git — cadv читает историю ревизий из репозитория проекта;
# libgl1/libglib2.0-0/libxrender1 — их требует OCP (ядро build123d) даже без экрана.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 libxrender1 \
 && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md /src/
COPY cadv /src/cadv
RUN pip install --no-cache-dir /src

# Клон проекта монтируется сюда; владелец — пользователь, сделавший push,
# а контейнер работает под его uid, поэтому git не должен ругаться на владельца.
RUN git config --system safe.directory '*'
WORKDIR /p
ENV HOME=/tmp
