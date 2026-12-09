# syntax=docker/dockerfile:1.7
#
# Dockerfile multietapa de MeloraServer.
#
# Produce dos imágenes desde el mismo código:
#   - melora-api    (target por defecto): sirve HTTP. NO lleva ffmpeg, yt-dlp
#     ni runtime de JavaScript: es el proceso expuesto a la red y no debe
#     contener un descargador que ejecuta código de terceros.
#   - melora-worker: todo lo anterior más ffmpeg y la cadena de adquisición
#     aislada. Nunca sirve HTTP (lo verifica la batería de pruebas, no el
#     build de la imagen).
#
# Probado en Windows con Docker Desktop (contenedores linux/amd64); en Linux lo
# construye y levanta la prueba e2e del compose de la release. No probado en
# linux/arm64 ni en macOS.

# ---------------------------------------------------------------------------
# Etapa "builder": resuelve dependencias con uv en un entorno con toolchain
# de compilación. Nada de esta etapa llega a las imágenes finales.
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS builder

# El entorno se construye ya en `/app/.venv`, su ruta definitiva. Construirlo
# en otra y copiarlo después deja los scripts de consola con un shebang que
# apunta a un intérprete inexistente, y el contenedor muere con un
# desconcertante "no such file or directory" señalando al propio script.
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# La versión importa: `uv.lock` está en formato `revision = 3`, que uv 0.5 no
# entiende. Se fija la misma serie con la que se generó el lockfile.
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

WORKDIR /build

# Copiar primero solo el manifiesto y el lockfile para aprovechar la caché
# de capas de Docker: reinstala dependencias solo si cambian.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src/ src/
COPY README.md ./
# `--no-editable`: el proyecto se instala como paquete dentro del entorno, no
# como enlace al árbol de fuentes del builder, que no existe en la imagen
# final.
RUN uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------------------
# Etapa "runtime-base": común a las dos imágenes finales. Python 3.12 slim,
# usuario no root, /data y /keyring (el llavero: fuera de /data a
# propósito para que ningún backup de /data lo recoja) como únicos puntos
# escribibles.
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS runtime-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

# Defecto de la imagen cuando no se fijan PUID/PGID: el usuario `melora` toma
# estos ids al arrancar. Quien quiera otros los pasa como variables de entorno.
ENV PUID=1000 \
    PGID=1000

# UID/GID fijos a 999: es solo el id con que se crea `melora` en la construccion
# (el punto de entrada lo ajusta a PUID/PGID al arrancar). Con un bind del anfitrion
# como destino de copias (`MELORA_BACKUP_HOST_PATH`) los permisos
# son los de la carpeta del anfitrion y `pg_dump` falla si no pertenece a este
# UID: sin numero fijo no se puede ni escribir la instruccion al operador, y una
# actualizacion de la imagen base podria asignar otro y dejar inaccesibles los
# volumenes existentes. Va aqui y no en `api` porque el worker tambien se
# beneficia.
RUN groupadd --system --gid 999 melora \
    && useradd --system --uid 999 --gid melora --home-dir /app --no-create-home melora \
    && mkdir -p /data/media /data/artwork /data/cache /data/instance /data/toolchain /data/tmp \
    && chown -R melora:melora /data \
    && mkdir -p /keyring \
    && chown melora:melora /keyring \
    && chmod 700 /keyring

WORKDIR /app
# Todo lo de `/app` queda de root y sin escritura para `melora`: el proceso de
# la aplicacion no puede plantar nada que el HEALTHCHECK o un `exec` como root
# ejecute despues.
COPY --from=builder /app/.venv /app/.venv
# El código ya viaja instalado dentro del entorno (`--no-editable`), así que
# no se copia `src/`: tener dos copias del mismo paquete solo invita a que un
# día se ejecute la que no es.
COPY pyproject.toml README.md /app/

# Arranca como root solo para ajustar `melora` a PUID/PGID y sus carpetas; el
# proceso final baja a ese usuario sin capacidades dentro del propio script.
COPY --chmod=0755 docker/melora-entrypoint.sh /usr/local/bin/melora-entrypoint

# ---------------------------------------------------------------------------
# Imagen "melora-api": sin ffmpeg, sin yt-dlp, sin runtime de JavaScript.
# Solo sirve HTTP.
# ---------------------------------------------------------------------------
FROM runtime-base AS melora-api
USER root
# Defectos de contenedor, distintos de los del codigo: dentro de Docker la API
# escucha en todas las interfaces (si no, el puerto publicado no llega) y la
# copia nocturna esta encendida. Fuera de Docker siguen mandando los del codigo.
ENV MELORA_API_HOST=0.0.0.0 \
    MELORA_NIGHTLY_BACKUP_ENABLED=true
# Cliente de PostgreSQL para `pg_dump` y `pg_restore`. Solo en `api`;
# el worker no lo recibe. El major se fija a proposito, no el metapaquete: una
# reconstruccion futura no debe cambiarlo sin que nadie lo decida.
#
# **El major es el 16, el MISMO que el servidor, y viene del repositorio PGDG.**
# Para VOLCAR basta un cliente >= servidor, pero para RESTAURAR no: con el 17 de
# Debian trixie la restauracion no funcionaba en ninguna direccion. `pg_dump` 17 escribe el archivo
# en formato 1.16, que el cliente 16 no sabe leer, y al restaurar el propio 17
# emite `SET transaction_timeout = 0` --del preambulo del cliente, no del
# volcado-- que el servidor 16 rechaza, matando la restauracion entera. O sea
# que la copia era irrestaurable. Debian trixie no trae el 16, pero
# apt.postgresql.org si, asi que se anade el repositorio oficial del proyecto
# PostgreSQL con su clave.
#
# Si el servidor sube de major, hay que tocar este fichero Y el `postgres:` del
# compose a la vez: desajustarlos es justo el fallo que esto arregla.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && curl -fsS https://www.postgresql.org/media/keys/ACCC4CF8.asc \
        | gpg --dearmor -o /usr/share/keyrings/pgdg.gpg \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/keyrings/pgdg.gpg] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && apt-get purge -y curl gnupg \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*
# Destino de las copias: raiz 0700 y propiedad de `melora`. Sin
# esto, un volumen con nombre montado en una ruta inexistente en la imagen queda
# root:root 0755 y `pg_dump` no podria escribir. Solo en `api`, nunca en
# `runtime-base`: el worker no recibe `/backups`.
RUN mkdir -p /backups \
    && chown melora:melora /backups \
    && chmod 700 /backups

EXPOSE 8000

# Mientras dura la fase de preparación no hay socket, así que esta sonda falla
# a propósito hasta que `melora api` empieza a servir.
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s --retries=5 \
    CMD python -c "import sys, urllib.request; \
    sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"

ENTRYPOINT ["melora-entrypoint", "melora", "api"]

# ---------------------------------------------------------------------------
# Imagen "melora-worker": todo lo de runtime-base más ffmpeg (subproceso).
# El runtime de JavaScript (Deno) y los scripts del solucionador
# (yt-dlp-ejs) NO vienen de apt: van fijados con hash en el venv de yt-dlp,
# junto a el, para resolver challenges sin descargar nada.
#
# yt-dlp NO va en este `pyproject.toml`: nunca se importa en el proceso
# `api`, y en el worker se ejecuta siempre como subproceso, nunca en
# proceso. Vive en un entorno virtual propio y aislado, separado del de la
# aplicación.
#
# Ese entorno aislado está en `/opt/toolchain/ytdlp`, con la versión fijada y
# verificada por hash de `toolchain/ytdlp-requirements.txt`: es la que se
# usa por defecto y hace que el worker funcione sin red hacia PyPI.
#
# `/data/toolchain/ytdlp/<version>/` es donde el actualizador del worker instala
# versiones nuevas desde PyPI (al arrancar y luego cada 24 h), con un enlace
# `current` al activo. Una versión nueva solo pasa a `current` si supera la
# prueba de humo; ante cualquier fallo `current` no se toca, y lo que se
# instala, se retira o falla queda auditado. Es estado de la instancia sin backup,
# montado como volumen y por tanto fuera de la imagen. Se usa `current` si
# existe y, si no, se cae a la versión de la imagen.
# ---------------------------------------------------------------------------
FROM runtime-base AS melora-worker

USER root
# Defecto de contenedor: cuatro ranuras, el tope de trabajos en paralelo; el
# codigo arranca con una.
ENV MELORA_WORKER_SLOTS=4
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# El entorno propio de yt-dlp. `--require-hashes` lo impone el fichero, que
# trae los hashes: si PyPI sirviera otra cosa, el build falla en vez de
# construir una imagen con un binario que nadie verificó.
#
# Se instala con `pip` del Python del sistema y **no** con `uv sync`, porque no
# es una dependencia del proyecto: es una herramienta externa que da la
# casualidad de estar escrita en Python. Mezclarla con `uv.lock` la convertiría
# en lo contrario de lo que se busca con el aislamiento.
COPY toolchain/ytdlp-requirements.txt /tmp/ytdlp-requirements.txt
RUN python -m venv /opt/toolchain/ytdlp \
    && /opt/toolchain/ytdlp/bin/pip install --no-cache-dir --require-hashes --only-binary :all: \
        -r /tmp/ytdlp-requirements.txt \
    && rm /tmp/ytdlp-requirements.txt \
    && /opt/toolchain/ytdlp/bin/yt-dlp --version \
    && /opt/toolchain/ytdlp/bin/deno --version \
    && chmod -R go-w /opt/toolchain

# El worker no sirve HTTP: no se publica ningún puerto. Tampoco lleva
# HEALTHCHECK: el heartbeat solo se registra en logs (`worker/main.py`), sin un
# fichero o endpoint que una sonda pueda consultar, y se omite a propósito en
# vez de simular uno que no comprobaría nada real.

ENTRYPOINT ["melora-entrypoint", "melora", "worker"]
