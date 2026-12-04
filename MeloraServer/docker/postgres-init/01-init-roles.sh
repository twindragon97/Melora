#!/usr/bin/env bash
set -euo pipefail

# Crea los cuatro roles de PostgreSQL de Melora (propietario, aplicación, worker
# y copias de seguridad) y la base de datos de la instancia, si no existen ya. En
# modo de alineación también fija la contraseña del superusuario.
#
# Docker solo ejecuta los scripts de /docker-entrypoint-initdb.d la primera
# vez que arranca con el volumen de datos vacío. Los guardas son para que,
# además, sea seguro volver a ejecutarlo a mano
# (`docker compose exec postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`)
# sin que falle ni duplique nada.
#
# Variables de entorno requeridas (nombres, nunca valores en este repositorio):
#   MELORA_DB_NAME
#   MELORA_DB_OWNER_USER, MELORA_DB_APP_USER, MELORA_DB_WORKER_USER
# Las entrega docker-compose.yml al contenedor `postgres`.
#
# Contraseñas: cada rol toma la de su variable (MELORA_DB_OWNER_PASSWORD,
# MELORA_DB_APP_PASSWORD, MELORA_DB_WORKER_PASSWORD, MELORA_DB_BACKUP_PASSWORD y
# POSTGRES_PASSWORD para el superusuario) si está definida y no está vacía; si no,
# la del fichero `${MELORA_DB_SECRETS_DIR:-/run/melora/db}/<rol>/password`, con
# <rol> = owner, app, worker, backup o superuser. La variable gana sobre el fichero.
#
# Modo de alineación (`MELORA_ROLES_ALIGN=1`): lo usa el punto de entrada de
# `postgres` en cada arranque sobre un volumen ya creado. Además de crear lo que
# falte, fija la contraseña de los roles que ya existen (superusuario incluido)
# con el valor actual de su variable o fichero. Sin esa variable el script no rota
# contraseñas. Para repetirlo a mano con el servidor en marcha:
# `docker compose exec -e MELORA_ROLES_ALIGN=1 postgres bash /docker-entrypoint-initdb.d/01-init-roles.sh`

# Con `bash -x` (o `set -x`) la traza imprime la expansión de cada orden, y
# `: "${VAR:?}"` expande el valor: con las contraseñas saldrían en claro por
# stderr, o sea a `docker logs`. Por eso la traza se apaga mientras se validan
# las variables y se restaura después. Las contraseñas no vuelven a expandirse
# en ningún otro sitio del script: `create_role` recibe el *nombre* de la
# variable, no su valor.
trace_was_on=0
case $- in *x*) trace_was_on=1 ;; esac
{ set +x; } 2>/dev/null

: "${MELORA_DB_NAME:?falta MELORA_DB_NAME}"
: "${MELORA_DB_OWNER_USER:?falta MELORA_DB_OWNER_USER}"
: "${MELORA_DB_APP_USER:?falta MELORA_DB_APP_USER}"
: "${MELORA_DB_WORKER_USER:?falta MELORA_DB_WORKER_USER}"
# El nombre del rol de copia es canónico y no configurable: vive también en
# `src/melora/platform/config.py` (BACKUP_USER) y en la migración 0076, que lo
# escribe literal. Si se cambia aquí hay que cambiarlo en los tres.
BACKUP_ROLE_NAME="melora_backup"

SECRETS_DIR="${MELORA_DB_SECRETS_DIR:-/run/melora/db}"

# Devuelve 0 si la contraseña del rol hay que leerla de su fichero (la variable
# está vacía o sin definir). La traza se apaga dentro: `[ -n "${!var}" ]` la
# imprimiría expandida.
password_is_in_file() {
    local variable_name="$1" trace_on=0 variable_is_set=0
    case $- in *x*) trace_on=1 ;; esac
    { set +x; } 2>/dev/null
    if [ -n "${!variable_name:-}" ]; then variable_is_set=1; fi
    if [ "$trace_on" = 1 ]; then set -x; fi
    [ "$variable_is_set" = 0 ]
}

# Ruta del fichero de contraseña de un rol. El del superusuario respeta un
# POSTGRES_PASSWORD_FILE ya definido.
password_file_path() {
    if [ "$1" = superuser ] && [ -n "${POSTGRES_PASSWORD_FILE:-}" ]; then
        printf '%s' "$POSTGRES_PASSWORD_FILE"
    else
        printf '%s/%s/password' "$SECRETS_DIR" "$1"
    fi
}

# Falla con un mensaje claro si ni la variable ni el fichero dan una contraseña.
# Con la traza apagada (ver arriba): `$(< fichero)` es el valor.
require_password_source() {
    local variable_name="$1" secret_name="$2" password_file
    if ! password_is_in_file "$variable_name"; then
        return
    fi
    password_file="$(password_file_path "$secret_name")"
    if [ ! -r "$password_file" ] || [ -z "$(< "$password_file")" ]; then
        echo "error: ni ${variable_name} ni ${password_file} dan una contraseña" >&2
        exit 1
    fi
}
require_password_source MELORA_DB_OWNER_PASSWORD owner
require_password_source MELORA_DB_APP_PASSWORD app
require_password_source MELORA_DB_WORKER_PASSWORD worker
require_password_source MELORA_DB_BACKUP_PASSWORD backup
if [ "${MELORA_ROLES_ALIGN:-0}" = 1 ]; then
    require_password_source POSTGRES_PASSWORD superuser
fi

if [ "$trace_was_on" = 1 ]; then
    set -x
fi

# Los cinco roles (el superusuario incluido) deben ser distintos. Si, por errata,
# uno de los nombres configurables coincidiera con otro o con el del rol de copia,
# `create_role` lo daría por «ya existía» y el script terminaría en verde dejando,
# por ejemplo, el rol «de solo lectura» con los privilegios DML que las
# migraciones conceden por nombre; y si coincidiera con el superusuario, la
# alineación fijaría dos contraseñas sobre el mismo rol y la aplicación se
# conectaría como superusuario. El mensaje nombra variables y roles, nunca
# contraseñas.
check_distinct_role_names() {
    local first_var="$1" first_name="$2" second_var="$3" second_name="$4"
    if [ "$first_name" = "$second_name" ]; then
        echo "error: ${first_var} y ${second_var} apuntan al mismo rol ('${first_name}'); deben ser distintos" >&2
        exit 1
    fi
}
check_distinct_role_names MELORA_DB_OWNER_USER "$MELORA_DB_OWNER_USER" MELORA_DB_APP_USER "$MELORA_DB_APP_USER"
check_distinct_role_names MELORA_DB_OWNER_USER "$MELORA_DB_OWNER_USER" MELORA_DB_WORKER_USER "$MELORA_DB_WORKER_USER"
check_distinct_role_names MELORA_DB_APP_USER "$MELORA_DB_APP_USER" MELORA_DB_WORKER_USER "$MELORA_DB_WORKER_USER"
check_distinct_role_names MELORA_DB_OWNER_USER "$MELORA_DB_OWNER_USER" "rol de copia (BACKUP_ROLE_NAME)" "$BACKUP_ROLE_NAME"
check_distinct_role_names MELORA_DB_APP_USER "$MELORA_DB_APP_USER" "rol de copia (BACKUP_ROLE_NAME)" "$BACKUP_ROLE_NAME"
check_distinct_role_names MELORA_DB_WORKER_USER "$MELORA_DB_WORKER_USER" "rol de copia (BACKUP_ROLE_NAME)" "$BACKUP_ROLE_NAME"
check_distinct_role_names POSTGRES_USER "${POSTGRES_USER:-postgres}" MELORA_DB_OWNER_USER "$MELORA_DB_OWNER_USER"
check_distinct_role_names POSTGRES_USER "${POSTGRES_USER:-postgres}" MELORA_DB_APP_USER "$MELORA_DB_APP_USER"
check_distinct_role_names POSTGRES_USER "${POSTGRES_USER:-postgres}" MELORA_DB_WORKER_USER "$MELORA_DB_WORKER_USER"
check_distinct_role_names POSTGRES_USER "${POSTGRES_USER:-postgres}" "rol de copia (BACKUP_ROLE_NAME)" "$BACKUP_ROLE_NAME"

# El nombre del rol viaja como **variable de psql** y la contraseña como
# **variable de entorno** que psql lee con `\getenv`; ambas se convierten en
# sentencias con `format()` + `\gexec`. Nunca se expanden dentro del texto SQL:
# una contraseña con una comilla simple, interpolada a mano, cerraría la cadena
# y dejaría ejecutar SQL arbitrario como superusuario.
#
# La contraseña NO va con `-v`: eso la pondría en `argv`, visible con `ps` o
# `docker top` mientras corre. Y si el `CREATE ROLE` fallara, PostgreSQL
# registra la sentencia fallida —con la clave— en su propio log, donde `\o` no
# llega; `\getenv` solo evita que la clave esté en argv. Para el log, la sesión
# fija `log_min_error_statement = 'panic'` (ámbito de sesión, no toca la
# configuración del clúster; el init es superusuario, y el ajuste es SUSET),
# así que el error se registra pero ya no la sentencia. Ese ajuste cubre el
# fallo; `log_statement = 'none'` y `log_min_duration_statement = -1` cubren un
# clúster con registro verboso (`log_statement = 'all'` o duración 0), que
# registraría el `CREATE ROLE` aunque no falle. El registro por muestreo tiene
# umbral propio y no depende de `log_min_duration_statement`, de ahí también
# `log_min_duration_sample = -1`, `log_statement_sample_rate = 0` y
# `log_transaction_sample_rate = 0` (existen desde PostgreSQL 13).
#
# `create_role` recibe el NOMBRE de la variable de entorno con la contraseña
# (que docker-compose ya exportó al contenedor), no su valor: así ni `bash -x`
# la ve como argumento posicional. `psql` recibe ese nombre con `-v` y lo pasa
# a `\getenv`, que interpola `:password_env` como argumento de metacomando.
# Todas las invocaciones de `psql` llevan `-X` para ignorar un `~/.psqlrc` o
# `PSQLRC` que, con `\set ECHO queries`, imprimiría las consultas sustituidas.
#
# Tampoco pueden ir dentro de un bloque `DO $$ ... $$`: psql **no** sustituye
# variables dentro de un entrecomillado por dólar, y la sentencia llega literal
# con los dos puntos, que es un error de sintaxis.
#
# **La fuga la causaba el `;`, no `\gexec`.** Con `SELECT format(...);` seguido
# de `\gexec`, psql imprime el resultado del SELECT —la sentencia entera, con la
# contraseña— y además la ejecuta, o sea que la consulta corre dos veces. Sin el
# `;`, solo con `\gexec`, la sentencia generada no se imprime. Medido el
# 2026-11-20. Por eso la sentencia no lleva `;`: no lo repongas.
# `\o /dev/null` se deja como segunda línea de defensa, para que, si alguien
# repone un `;`, la clave siga sin salir por la consola.
#
# Este script es idempotente: sin `MELORA_ROLES_ALIGN=1`, un rol que ya existe
# conserva la contraseña que tenía; con él, se le fija la actual. La línea de
# salida distingue «creado», «ya existía» y «alineada»; el nombre del rol no es
# secreto, la contraseña sí.
#
# Si la variable está vacía, la contraseña sale del fichero del rol: psql la lee
# con una orden de comillas inversas (`cat "$MELORA_ROLE_PASSWORD_FILE"`), de modo
# que ni el valor ni nada que lo contenga pasa por `argv`; solo la ruta, que no es
# secreta, viaja por el entorno de esa única invocación de psql.
#
# Con `MELORA_ROLES_ALIGN=1` un rol que ya existe recibe `ALTER ROLE ... PASSWORD`
# en vez de dejarse como está.
create_role() {
    local role_name="$1" password_env="$2" secret_name="$3" role_exists
    local password_from_file=false password_file="" role_already_exists=false
    if password_is_in_file "$password_env"; then
        password_from_file=true
        password_file="$(password_file_path "$secret_name")"
    fi
    role_exists=$(psql -X -tA -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -v role_name="$role_name" <<-'SQL'
        SELECT 1 FROM pg_roles WHERE rolname = :'role_name'
SQL
    )
    if [ -n "$role_exists" ]; then
        role_already_exists=true
        if [ "${MELORA_ROLES_ALIGN:-0}" != 1 ]; then
            echo "rol ${role_name}: ya existía (contraseña sin cambios)"
            return
        fi
    fi
    MELORA_ROLE_PASSWORD_FILE="$password_file" \
    psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        -v role_name="$role_name" -v password_env="$password_env" \
        -v from_file="$password_from_file" -v role_exists="$role_already_exists" <<-'SQL'
        SET log_min_error_statement = 'panic';
        SET log_statement = 'none';
        SET log_min_duration_statement = -1;
        SET log_min_duration_sample = -1;
        SET log_statement_sample_rate = 0;
        SET log_transaction_sample_rate = 0;
        \if :from_file
            \set role_password `cat "$MELORA_ROLE_PASSWORD_FILE"`
        \else
            \getenv role_password :password_env
        \endif
        \o /dev/null
        SELECT format(CASE WHEN :role_exists THEN 'ALTER ROLE %I PASSWORD %L'
                           ELSE 'CREATE ROLE %I LOGIN PASSWORD %L' END,
                      :'role_name', :'role_password')
        \gexec
        \o
SQL
    if [ "$role_already_exists" = true ]; then
        echo "rol ${role_name}: contraseña alineada"
    else
        echo "rol ${role_name}: creado"
    fi
}

# `melora_owner` es el propietario del esquema (único con permiso de
# ALTER TABLE / DISABLE TRIGGER); `melora_app` y `melora_worker` solo
# necesitan poder conectar y autenticarse aquí. El resto de sus privilegios
# (DML tabla a tabla) los concede cada migración según van llegando las
# tablas, no este script (ADR-0004 §7.1).
if [ "${MELORA_ROLES_ALIGN:-0}" = 1 ]; then
    create_role "$POSTGRES_USER" POSTGRES_PASSWORD superuser
fi
create_role "$MELORA_DB_OWNER_USER" MELORA_DB_OWNER_PASSWORD owner
create_role "$MELORA_DB_APP_USER" MELORA_DB_APP_PASSWORD app
create_role "$MELORA_DB_WORKER_USER" MELORA_DB_WORKER_PASSWORD worker
# `melora_backup` solo lee (ADR-0044). Aquí se **crea** y se le da CONNECT, y nada
# más: su SELECT lo concede la migración 0076 con `ON ALL TABLES` más
# privilegios por omisión, no tabla a tabla como a los otros dos. Crearlo no puede ir en una migración (`melora_owner` no tiene CREATEROLE),
# pero conceder SELECT sobre objetos de `melora_owner` sí.
#
# Aquí tuvo `GRANT pg_read_all_data` y se retiró el 2026-11-19 (ADR-0044 §1): ese
# rol predefinido es **global al clúster** y alcanza `pg_authid.rolpassword` y
# `pg_shadow`, o sea los verificadores SCRAM de todos los roles, el superusuario
# incluido. Medido, no supuesto. Un rol que existe para leer datos de la copia no
# debe poder leer credenciales, y revocar CONNECT no lo cierra porque `pg_authid`
# no pertenece a ninguna base.
create_role "$BACKUP_ROLE_NAME" MELORA_DB_BACKUP_PASSWORD backup

# `CREATE DATABASE` no admite `IF NOT EXISTS`, de ahí el `WHERE NOT EXISTS`.
psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_DB_NAME" -v owner_user="$MELORA_DB_OWNER_USER" <<-'SQL'
    SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'owner_user')
    WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name');
    \gexec
SQL

psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db_name="$MELORA_DB_NAME" -v app_user="$MELORA_DB_APP_USER" \
    -v worker_user="$MELORA_DB_WORKER_USER" \
    -v backup_user="$BACKUP_ROLE_NAME" <<-'SQL'
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'app_user');
    \gexec
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'worker_user');
    \gexec
    SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db_name', :'backup_user');
    \gexec
SQL

# Límites de tiempo del rol del worker (ADR-0028 §2.7). No pueden ir en una
# migración: `melora_owner` no es superusuario ni tiene CREATEROLE. El motor del
# worker (`create_worker_engine`) fija los mismos valores al conectar, que es lo
# que cubre un volumen ya creado donde este script no vuelve a ejecutarse.
# `ALTER ROLE ... SET` es idempotente.
psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v worker_user="$MELORA_DB_WORKER_USER" <<-'SQL'
    SELECT format('ALTER ROLE %I SET statement_timeout = %L', :'worker_user', '30s');
    \gexec
    SELECT format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', :'worker_user', '10s');
    \gexec
SQL
