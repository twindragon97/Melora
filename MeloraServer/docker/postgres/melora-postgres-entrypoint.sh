#!/usr/bin/env bash
set -Eeuo pipefail

# Envoltorio del punto de entrada oficial de `postgres`. En cada arranque:
#   1. genera, si faltan, las contraseñas internas de la base (un fichero por rol);
#   2. si el volumen de datos ya existe, alinea los roles con esos ficheros
#      (creando los que falten) con un servidor temporal sin red;
#   3. cede el control al `docker-entrypoint.sh` oficial.
#
# Ficheros: `${MELORA_DB_SECRETS_DIR:-/run/melora/db}/<rol>/password`, con <rol> =
# superuser, owner, app, worker o backup. Nunca se regenera uno que ya tenga
# contenido. Una variable `MELORA_DB_<ROL>_PASSWORD` (o POSTGRES_PASSWORD) definida
# y no vacía gana sobre el fichero de su rol, y entonces no se genera ninguno.
#
# Ninguna contraseña pasa por `argv`, ni por el entorno de este proceso, ni se
# imprime: los ficheros se escriben desde una tubería con `umask` restrictivo, y
# quien las aplica es `01-init-roles.sh`, que las lee desde psql.

SECRETS_DIR="${MELORA_DB_SECRETS_DIR:-/run/melora/db}"
OFFICIAL_ENTRYPOINT=/usr/local/bin/docker-entrypoint.sh
ROLES_SCRIPT="${MELORA_ROLES_SCRIPT:-/docker-entrypoint-initdb.d/01-init-roles.sh}"
export PGDATA="${PGDATA:-/var/lib/postgresql/data}"
export POSTGRES_USER="${POSTGRES_USER:-postgres}"

declare -A PASSWORD_VARIABLE=(
    [superuser]=POSTGRES_PASSWORD
    [owner]=MELORA_DB_OWNER_PASSWORD
    [app]=MELORA_DB_APP_PASSWORD
    [worker]=MELORA_DB_WORKER_PASSWORD
    [backup]=MELORA_DB_BACKUP_PASSWORD
)
ROLE_NAMES=(superuser owner app worker backup)

# 32 bytes aleatorios en hexadecimal, sin salto de línea. Se escribe a un
# temporal del mismo directorio y se renombra, para que nadie lea un fichero a medias.
generate_password_file() {
    local role="$1" directory password_file temporary
    directory="${SECRETS_DIR}/${role}"
    password_file="${directory}/password"
    mkdir -p "$directory"
    chmod 0755 "$directory"
    if grep -q '[^[:space:]]' "$password_file" 2>/dev/null; then
        return
    fi
    temporary="$(umask 077 && mktemp "${directory}/.password.XXXXXX")"
    head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$temporary"
    chmod 0444 "$temporary"
    mv -f "$temporary" "$password_file"
    echo "contraseña de ${role}: generada"
}

ensure_password_files() {
    local role variable_name
    for role in "${ROLE_NAMES[@]}"; do
        variable_name="${PASSWORD_VARIABLE[$role]}"
        if [ -n "${!variable_name:-}" ]; then
            continue
        fi
        if [ "$role" = superuser ] && [ -n "${POSTGRES_PASSWORD_FILE:-}" ]; then
            continue
        fi
        generate_password_file "$role"
    done
    if [ -z "${POSTGRES_PASSWORD:-}" ] && [ -z "${POSTGRES_PASSWORD_FILE:-}" ]; then
        export POSTGRES_PASSWORD_FILE="${SECRETS_DIR}/superuser/password"
    fi
}

socket_directory=""
temporary_server_running=0

stop_temporary_server() {
    if [ "$temporary_server_running" = 1 ]; then
        temporary_server_running=0
        gosu postgres pg_ctl -D "$PGDATA" -m fast -w stop > /dev/null || true
    fi
    if [ -n "$socket_directory" ]; then
        rm -rf "$socket_directory"
    fi
}

# Servidor temporal solo por socket, en un directorio propio: el healthcheck
# consulta el socket por defecto, así que no da el servicio por sano mientras se alinea.
align_roles_with_files() {
    local official_functions="source ${OFFICIAL_ENTRYPOINT}"
    trap stop_temporary_server EXIT
    # Deja PGDATA y /var/run/postgresql con el propietario que espera el servidor.
    bash -c "${official_functions}; docker_create_db_directories"
    socket_directory="$(mktemp -d)"
    chown postgres "$socket_directory"
    chmod 0700 "$socket_directory"

    gosu postgres bash -c \
        "${official_functions}; docker_temp_server_start postgres -c unix_socket_directories=\"\$1\"" \
        melora-align "$socket_directory" > /dev/null
    temporary_server_running=1

    if ! gosu postgres psql -X -w -h "$socket_directory" -U "$POSTGRES_USER" -d postgres -tAc 'SELECT 1' > /dev/null; then
        echo "error: el socket local de PostgreSQL rechaza al superusuario sin contraseña (pg_hba.conf)." >&2
        echo "No se pueden alinear las contraseñas de los roles con sus ficheros; revisa pg_hba.conf." >&2
        exit 1
    fi

    gosu postgres env PGHOST="$socket_directory" MELORA_ROLES_ALIGN=1 bash "$ROLES_SCRIPT"
    stop_temporary_server
    trap - EXIT
}

mkdir -p "$SECRETS_DIR"
chmod 0755 "$SECRETS_DIR"
ensure_password_files

if [ -s "${PGDATA}/PG_VERSION" ]; then
    align_roles_with_files
fi

if [ "$#" -eq 0 ]; then
    set -- postgres
fi
exec "$OFFICIAL_ENTRYPOINT" "$@"
