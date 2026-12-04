# M26 — Descubrimiento (2026-12-04)

Endurecimiento y preparación de la release final. Requisitos del owner en D-432. Este documento recoge lo medido
antes de especificar; las decisiones se toman después, con el owner.

## 1. Lo que M26 tiene asignado

**Requisitos del owner (D-432):**
1. Despliegue robusto: errores al cambiar parámetros en ZimaOS. Revisarlo, sin ser el foco.
2. Compose mínimo, que arranque siempre; el resto de parámetros en documentación aparte.
3. Variables comunes a `api` y `worker` en un solo sitio.
4. Comentarios del código sin referencias internas (~8.300 en ~1.960 ficheros, pruebas incluidas, `third_party/`
   fuera).

**Aplazado explícitamente a M26:**
5. Proxy inverso de confianza declarada: leer `X-Forwarded-For` y el esquema sólo desde un proxy configurado (D-109;
   hoy `proxy_headers=False` en `api_entrypoint.py:196`, sin variable para declararlo).
6. IP de origen en las sesiones (D-109). Antes de implementarla hay que decidir: enmienda de D-28 y ADR-0006 §13,
   quién la ve y cuánto se guarda (y qué pasa al eliminar o seudonimizar).
7. Límites por IP de invitaciones y registro, que detrás del túnel son globales (ADR-0039 §4).
8. Documentar el despliegue detrás de un proxy.
9. Plazo de escritura en el stream SSE (improvements §28.9, m19-review A14-R1).
10. Avisos de terceros, incluido libmpv/media_kit (LGPL): ADR-0018 lo exige antes de distribuir. Hoy sólo existe
    `showLicensePage`, que no lista libmpv.

**Fase 9 del roadmap sin milestone propio** (observabilidad, rendimiento y perfil mínimo de 2 GB, pruebas end-to-end,
perfil de proxy con TLS, SPDX y política de contribuciones, cadencia de imágenes). El backup ya se hizo en M25.

## 2. Despliegue: lo medido

Fuente: `MeloraServer/deploy/docker-compose.yml` (392 líneas, ~80 menciones a `MELORA_`), `deploy/env.example`,
`src/melora/platform/config.py`.

**Variables.** Obligatorias para arrancar: las de la base (host, puerto, nombre, tres usuarios de rol y sus
contraseñas), la del superusuario de PostgreSQL y, sólo la primera vez, el Owner inicial. Unas 90 de ajuste fino
tienen defecto y casi todas están acotadas. Repetidas fuera del ancla compartida: `SECRET_KEY*` (3 servicios),
`LASTFM_*` y `PUBLIC_URL` (2).

**Volúmenes.** Hoy ocho. Imprescindibles: `pgdata`, `media`, `keyring` e `instance`. Recomendables: `artwork` y
`backups`. Regenerables: `cache` y `toolchain`. La imagen corre con UID 999: una carpeta del anfitrión que no sea de
ese UID impide escribir.

**Puntos frágiles al cambiar un parámetro:**
1. Cambiar el nombre de la base, los usuarios de rol o sus contraseñas **tras el primer arranque** no tiene efecto en
   PostgreSQL (los roles se crean sólo con el volumen vacío), y `api` entra en bucle con «PostgreSQL no está
   disponible», un mensaje engañoso. Es el candidato más probable de los errores del owner (inferencia).
2. Cambiar o retirar la clave maestra con datos existentes: el arranque se niega a propósito.
3. Una variable de ajuste fino inválida sólo registra el tipo de excepción, sin nombrar la variable, y después de
   migrar (`api_entrypoint.py:178`).
4. `LOG_LEVEL` inválido y varios `int()`/`float()` crudos dan una traza en vez de un mensaje de configuración.
5. Marcadores literales en `env.example` (`<USUARIO_OWNER>`) que se usan tal cual si no se editan (sin comprobar si
   el bootstrap los rechaza).
6. Características del compose que el importador de ZimaOS podría no soportar (sin verificar): `${VAR:?}`,
   `configs.content`, `profiles`, anclas, imagen `latest`.

**Propuesta de la auditoría:** dar defecto en el código a host, puerto, nombre de base y usuarios de rol; compose
mínimo con anclas para lo poco que se repita (descartado `env_file`, porque repartiría todas las contraseñas a todos
los servicios y ZimaOS importa el compose solo); y `deploy/PARAMETERS.md` con: obligatorias y qué no se puede cambiar
después, red y proxy, Owner inicial, clave maestra, copias, Last.fm, worker y yt-dlp, ajuste fino (tabla), volúmenes y
UID, ZimaOS paso a paso y solución de problemas por mensaje.
