#!/usr/bin/env bash
set -euo pipefail

# Crea los tres roles de PostgreSQL de Melora (ADR-0004 §7.1) y la base de
# datos de la instancia, si no existen ya.
#
# Docker solo ejecuta los scripts de /docker-entrypoint-initdb.d la primera
# vez que arranca con el volumen de datos vacío. Los guardas `IF NOT
# EXISTS`/comprobación previa son para que, además, sea seguro volver a
# ejecutar este script a mano
# (`docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`)
# sin que falle ni duplique nada.
#
# Variables de entorno requeridas (nombres, nunca valores en este repositorio):
#   MELORA_DB_NAME
#   MELORA_DB_OWNER_USER, MELORA_DB_OWNER_PASSWORD
#   MELORA_DB_APP_USER,   MELORA_DB_APP_PASSWORD
#   MELORA_DB_WORKER_USER, MELORA_DB_WORKER_PASSWORD
# Las entrega docker-compose.yml al contenedor `postgres`; salen, en última
# instancia, del `.env` del operador, que nunca se versiona.

: "${MELORA_DB_NAME:?falta MELORA_DB_NAME}"
: "${MELORA_DB_OWNER_USER:?falta MELORA_DB_OWNER_USER}"
: "${MELORA_DB_OWNER_PASSWORD:?falta MELORA_DB_OWNER_PASSWORD}"
: "${MELORA_DB_APP_USER:?falta MELORA_DB_APP_USER}"
: "${MELORA_DB_APP_PASSWORD:?falta MELORA_DB_APP_PASSWORD}"
: "${MELORA_DB_WORKER_USER:?falta MELORA_DB_WORKER_USER}"
: "${MELORA_DB_WORKER_PASSWORD:?falta MELORA_DB_WORKER_PASSWORD}"

# `melora_owner` es el propietario del esquema (único con permiso de
# ALTER TABLE / DISABLE TRIGGER); `melora_app` y `melora_worker` solo
# necesitan poder conectar y autenticarse aquí, el resto de sus privilegios
# (DML tabla a tabla) los concede cada migración según van llegando las
# tablas, no este script (ADR-0004 §7.1).
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<-SQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${MELORA_DB_OWNER_USER}') THEN
            CREATE ROLE "${MELORA_DB_OWNER_USER}" LOGIN PASSWORD '${MELORA_DB_OWNER_PASSWORD}';
        END IF;
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${MELORA_DB_APP_USER}') THEN
            CREATE ROLE "${MELORA_DB_APP_USER}" LOGIN PASSWORD '${MELORA_DB_APP_PASSWORD}';
        END IF;
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${MELORA_DB_WORKER_USER}') THEN
            CREATE ROLE "${MELORA_DB_WORKER_USER}" LOGIN PASSWORD '${MELORA_DB_WORKER_PASSWORD}';
        END IF;
    END
    \$\$;
SQL

# `CREATE DATABASE` no admite `IF NOT EXISTS` en PostgreSQL: se comprueba
# antes con una consulta aparte.
database_exists=$(psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname = '${MELORA_DB_NAME}'")

if [ "$database_exists" != "1" ]; then
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -c "CREATE DATABASE \"${MELORA_DB_NAME}\" OWNER \"${MELORA_DB_OWNER_USER}\""
fi

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<-SQL
    GRANT CONNECT ON DATABASE "${MELORA_DB_NAME}" TO "${MELORA_DB_APP_USER}";
    GRANT CONNECT ON DATABASE "${MELORA_DB_NAME}" TO "${MELORA_DB_WORKER_USER}";
SQL
