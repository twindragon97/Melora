#!/bin/sh
# Punto de entrada de las imagenes de Melora: ajusta el usuario `melora` a
# PUID/PGID, deja suyas las carpetas de datos y baja privilegios antes de lanzar
# el comando recibido. Si el contenedor ya arranca sin ser root (`user:` en el
# compose o `--user`), no toca nada y ejecuta el comando tal cual.
set -eu

PROGRAM=melora-entrypoint
DEFAULT_ID=999
MAX_ID=2147483647
# Carpetas que solo se re-asignan si son un volumen con nombre de Docker: si son
# un bind del anfitrion, su propietario es del operador y no se toca nunca.
VOLUME_ONLY_PATHS="/data/media /backups"

log() {
    printf '%s: %s\n' "$PROGRAM" "$*" >&2
}

fail() {
    status=$1
    shift
    log "$*"
    exit "$status"
}

if [ "$(id -u)" -ne 0 ]; then
    exec "$@"
fi

# Valida una variable de id (nombre en $1, valor en $2): entero de 1 a MAX_ID.
check_id() {
    case $2 in
        '' | *[!0-9]* | 0*)
            fail 64 "$1 debe ser un entero entre 1 y $MAX_ID, y es '$2'"
            ;;
    esac
    if [ "${#2}" -gt 10 ] || [ "$2" -gt "$MAX_ID" ]; then
        fail 64 "$1 debe ser un entero entre 1 y $MAX_ID, y es '$2'"
    fi
}

requested_uid=${PUID:-}
requested_gid=${PGID:-}
if [ -z "$requested_uid" ] && [ -z "$requested_gid" ]; then
    requested_uid=$DEFAULT_ID
    requested_gid=$DEFAULT_ID
elif [ -z "$requested_uid" ]; then
    requested_uid=$requested_gid
elif [ -z "$requested_gid" ]; then
    requested_gid=$requested_uid
fi
check_id PUID "$requested_uid"
check_id PGID "$requested_gid"
uid=$requested_uid
gid=$requested_gid

# Se reescriben solo las lineas de `melora`; `usermod -u` volveria a asignar el
# propietario de todo el directorio personal (`/app`, que contiene el entorno
# virtual).
rewrite_account_files() {
    scratch_passwd=$(mktemp /etc/passwd.XXXXXX) || return 1
    scratch_group=$(mktemp /etc/group.XXXXXX) || return 1
    sed "s/^melora:\([^:]*\):[0-9]*:[0-9]*:/melora:\1:$uid:$gid:/" /etc/passwd >"$scratch_passwd" || return 1
    sed "s/^melora:\([^:]*\):[0-9]*:/melora:\1:$gid:/" /etc/group >"$scratch_group" || return 1
    chmod 644 "$scratch_passwd" "$scratch_group" || return 1
    mv "$scratch_passwd" /etc/passwd || return 1
    mv "$scratch_group" /etc/group || return 1
}

if [ "$(id -u melora)" != "$uid" ] || [ "$(id -g melora)" != "$gid" ]; then
    if ! rewrite_account_files; then
        rm -f /etc/passwd.?????? /etc/group.??????
        fail 78 "no se puede ajustar el usuario melora a $uid:$gid; arranca el contenedor con user: \"$uid:$gid\" en el compose"
    fi
    log "usuario melora ajustado a $uid:$gid"
fi

# Rellena mount_found (yes, no, unknown), mount_root y mount_opts para la ruta $1.
mount_of() {
    mount_found=no
    mount_root=
    mount_opts=
    if [ ! -r /proc/self/mountinfo ]; then
        mount_found=unknown
        return 0
    fi
    while read -r _ _ _ candidate_root candidate_point candidate_opts _; do
        if [ "$candidate_point" = "$1" ]; then
            mount_found=yes
            mount_root=$candidate_root
            mount_opts=$candidate_opts
        fi
    done </proc/self/mountinfo
}

claim_tree() {
    tree_root=$1
    if [ "$(stat -c %u:%g "$tree_root")" = "$uid:$gid" ]; then
        return 0
    fi
    log "ajustando propietario de $tree_root a $uid:$gid"
    entries=$(find "$tree_root" -mindepth 1 \( ! -user "$uid" -o ! -group "$gid" \) -print 2>/dev/null | wc -l)
    find "$tree_root" -mindepth 1 \( ! -user "$uid" -o ! -group "$gid" \) -exec chown -h "$uid:$gid" {} +
    chown -h "$uid:$gid" "$tree_root"
    log "propietario de $tree_root ajustado: $((entries + 1)) entradas"
}

for owned_path in ${MELORA_OWNED_PATHS:-}; do
    [ -e "$owned_path" ] || continue
    mount_of "$owned_path"
    case ",$mount_opts," in
        *,ro,*)
            log "$owned_path esta montada en solo lectura: no se toca"
            continue
            ;;
    esac
    case " $VOLUME_ONLY_PATHS " in
        *" $owned_path "*)
            case $mount_found in
                unknown)
                    log "no se puede leer la tabla de montajes: $owned_path no se toca"
                    continue
                    ;;
                yes)
                    case $mount_root in
                        */volumes/*/_data) ;;
                        *)
                            log "$owned_path es una carpeta del anfitrion: no se toca"
                            continue
                            ;;
                    esac
                    ;;
            esac
            ;;
    esac
    claim_tree "$owned_path"
done

exec setpriv --reuid="$uid" --regid="$gid" --init-groups --no-new-privs \
    --inh-caps=-all --bounding-set=-all -- "$@"
