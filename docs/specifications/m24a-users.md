# M24a · Administración de usuarios, cuenta propia y diario de seguridad

Fecha: 2026-11-06. Diseño del `system-architect`, sin código. Arquitectura: **ADR-0039** (Accepted, D-333), que manda
sobre este documento: si algo aquí lo contradice, gana el ADR y esto se corrige. Estado: **borrador para aprobación
del owner**, sub-entrega por sub-entrega.

Entradas vinculantes: D-327..D-333 (`docs/discovery/open-questions.md`, OQ:4702-4816). Estado medido:
`docs/discovery/m24a-technical-state.md` (`TS`). Auditorías: `docs/quality/m24a-review-audit.md`. Maquetas 1:1:
`docs/design/m24a-mobile.html` (marcos `01`..`11`) y `docs/design/m24a-desktop.html` (marcos `D01`..`D11`, `W1`, `W2`;
`W3` retirada por D-332.1). Prefijos `S:` = `MeloraServer/src/melora/`, `C:` = `MeloraClient/lib/`.

Marcas: `[ADR §n]` decidido en ADR-0039 · `[OWNER D-n]` decisión del owner · `[PROPIO]` propuesta de esta spec, dicha
como propia · `[SUPOSICIÓN]` lo tiene que confirmar el owner (lista en §9) · `[A VERIFICAR]` lo comprueba la pieza que
lo toque, sin re-derivarlo aquí.

Reglas de reparto que esta spec aplica (`.claude/rules/agent-boundaries.md`): **una pieza por encargo**; `S-n` lo hace
`server-engineer` con sus pruebas unitarias; `I-n` (integración) es **otra pieza**, de `test-verifier`, con el código ya
puesto; `C-n` es una pantalla o un controlador por encargo, de `flutter-client-engineer`. Toda pieza con migración
ejecuta la **batería completa** con `MELORA_DB_NAME=melora_ci`. Toda mutación de prueba se revierte antes de informar.

---

## 0. Resumen y troceado

| Entrega | Contenido | Migraciones | Piezas |
|---|---|---|---|
| **M24a-1a** · Cimientos de seguridad + cambiar contraseña | digest en `app_user` (H1, N3) y su relleno; diario de seguridad (§6 del ADR); break-glass escribe en el diario; `POST /me/password` | 0055, 0056, 0057 | S×7, I×3, C×1 |
| **M24a-1b** · Resto de «Tu cuenta» | email opcional y su cambio; nombre visible; avatar (B8); fila 2FA «Coming soon» | 0058, 0059 | S×4, I×1, C×3 |
| **M24a-2** · Usuarios | lista y ficha reales; desactivar/reactivar; rol; concesiones (B3); eventos `account.*` y cierre de `/events` (B4); pantalla de auditoría | 0060 | S×7, I×2, C×4 |
| **M24a-3** · Invitaciones | `invitation`; crear/revocar/listar; `preview`/`register`; `/invite/{código}`; `MELORA_PUBLIC_URL` y `client_base_url` (B5); A4, N2, N4; purga | 0062 | S×8, I×2, C×4 |
| **M24a-4** · Reset por admin | `credential_reset`; emisión; `/reset` con fragmento y CSP por hash (D-332); canje en la app; A3, N5, B7 | 0063 | S×5, I×2, C×2 |
| **M24a-5** · Borrar usuario | `delete_user_account` `SECURITY DEFINER` (A1, A2, N1); GRANTs `DELETE`; CLI y API por el mismo código; ataques | 0064, 0065 | S×4, I×2, C×1 |
| **M24a-6** · Traspaso de Owner | `POST /admin/users/{id}/owner-transfer` | — | S×1, I×1, C×1 |

### 0.1 Por qué M24a-1 se parte en 1a y 1b (propuesta pedida por el orquestador)

1. **El digest tiene que llegar antes que el diario, no en M24a-5.** ADR §6: el `subject_digest` de **todos** los tipos
   del diario se lee de `app_user` (H1), «así que no hay dos fuentes del mismo digest». La primera línea del diario
   (`credential_changed` al cambiar la contraseña) ya lo necesita. Por tanto las columnas `subject_digest` /
   `digest_key_version`, el disparador completo de N3 y el relleno al arrancar entran en la **primera** entrega. M24a-5
   sólo añade la función de borrado que las lee.
2. **Tamaño.** Digest + disparador + relleno + diario (tablas, escritor único, B1, vaciado ordenado B2, checkpoint, S4,
   break-glass) son ya, por sí solos, más que cualquier milestone hecho, y casi todo es invisible en el emulador. Sumar
   email, perfil y avatar (con su procesado de imágenes) a la misma revisión y auditoría la hace inmanejable.
3. **1a sigue siendo verificable por el owner:** el cambio de contraseña es el primer escritor real del diario y se ve
   en el emulador (marcos 10 / D10), así que la infraestructura no se aprueba a ciegas.
4. **1b es de bajo riesgo** y no toca el diario (el email no va al diario, ADR §5; el perfil y el avatar tampoco).

### 0.2 Divergencia con la numeración de ADR §10 (para el orquestador)

ADR §10 agrupa por objeto (`0055` = `invitation` + `credential_reset`, `0056` = email + digest, …). Esta spec numera
**en el orden de las entregas**, porque cada entrega se aprueba sola y una migración comitida es inmutable:

| ADR §10 | Esta spec | Contenido |
|---|---|---|
| 0056 (parte digest) | **0055** | `subject_digest`, `digest_key_version`, índice único, disparador N3 |
| 0057 | **0056** | `security_journal_state`, `security_journal_entry` |
| (ninguna: hallazgo B3 de la auditoría de 1a) | **0057** | `security_journal_state`: `REVOKE INSERT` a `melora_app` y disparador que solo deja subir `journal_generation` |
| 0056 (parte email) | **0058** | `app_user.email` nullable, único cuando existe |
| 0060 | **0059** | `user_avatar` |
| 0059 (parte grants) | **0060** | `INSERT/DELETE` de `melora_app` en `user_permission_grant` |
| (ninguna: arreglo B de la auditoría de M24a-2) | **0061** | `INSERT` por columnas en `user_permission_grant` |
| 0055 (parte invitación) | **0062** | `invitation` |
| 0055 (parte reset) | **0063** | `credential_reset` |
| 0058 | **0064** | `delete_user_account(...)`, `REVOKE TEMPORARY … FROM PUBLIC` |
| 0059 (parte borrado) | **0065** | `DELETE` de `melora_app` en las seis tablas de §1 |

**Corrección (M24a-1a F4):** la **0057** no es del ADR ni de 1b: es el endurecimiento B3 de 1a
(`0057_security_journal_grants`), una migración nueva porque la 0056 ya estaba comitida y es inmutable. Por eso las
migraciones de M24a-1b y siguientes, que eran 0057, 0058…, se desplazan una (0058 a 0064).

**Segunda corrección (M24a-2, 2026-11-07):** M24a-2 necesitó una migración más,
`0061_grant_column_privileges` (arreglo B de su auditoría: `INSERT` por columnas en `user_permission_grant`). Desde
ahí todo se desplaza una:

| Contenido | Antes | Ahora |
|---|---|---|
| `invitation` (M24a-3) | 0061 | **0062** |
| `credential_reset` (M24a-4) | 0062 | **0063** |
| `delete_user_account` (M24a-5) | 0063 | **0064** |
| `DELETE` en las seis tablas (M24a-5) | 0064 | **0065** |

Los números de §0, §4, §5 y §6 ya están corregidos.

El **contenido** de cada migración es el del ADR; sólo cambian número y agrupación. Números tentativos: si entre
entregas se comita otra migración, se corren. Los encargos citan **esta spec**, no la tabla del ADR. El orquestador
decide si anota la divergencia en el ADR.

### 0.3 Convenciones comunes a todas las entregas

- **Errores:** sobre el envoltorio de error existente `[A VERIFICAR]` (el de `SESSION_REVOKED`). Los `code` de esta spec
  son propuestas `[PROPIO]`, estables una vez publicados. Las denegaciones de `canActOn` llevan el **motivo** en `code`
  (B3: «pruebas negativas con el motivo estable»).
  **Decidido en S7:** los códigos se publican en el estilo del repositorio, en minúsculas y con punto
  (`auth.invalid_credentials`, `auth.session_revoked`). Los nombres en MAYÚSCULAS de esta spec son sólo etiquetas.
  Por ejemplo, `INVALID_CURRENT_PASSWORD` se publica como `auth.invalid_current_password` y `PASSWORD_POLICY` como
  `auth.password_policy`. Cada pieza nueva sigue el mismo criterio.
- **Política de contraseña (medida en S7):** es la de `validate_password_policy`, de ADR-0006 §4: entre **10** y 256
  caracteres, con lista de denegación y sin el nombre del producto ni el de la instancia. El texto de las maquetas se
  corrigió a «At least 10 characters».
- **Contraseña actual errónea en una ruta con sesión → `403 INVALID_CURRENT_PASSWORD`, nunca `401`.** Un `401` sobre
  una sesión válida lo puede tratar la capa HTTP del cliente como sesión muerta (refresco o salida), y 09b / D09b exigen
  que el error se quede bajo el campo. `[A VERIFICAR]` en la primera pieza de cliente que el interceptor decide por
  `code` y no sólo por estado.
- **Rutas no fijadas en ADR-0039:** se proponen bajo `/api/v1/admin/users…` y `/api/v1/me/…`. `[A VERIFICAR]` contra
  ADR-0006 y ADR-0011 por si ya fijan otra forma; si la fijan, gana la suya.
- **Reautenticación reciente (ADR-0006 §8):** el ADR la exige en borrado, emisión de reset y traspaso. Para desactivar,
  cambiar rol y concesiones `[A VERIFICAR]` lo que diga ADR-0006 §8; si no dice nada, **no** se pide `[PROPIO]`.
- **Orden de bloqueo N5 en toda operación de seguridad:** Argon2 y cálculos caros fuera de la transacción → filas de
  `app_user` en orden de `id` → filas de la operación → `security_journal_state` el último, justo antes del commit.
- **B1, comportamiento con el diario no disponible:** restrictivas siguen (con `journaled_at = NULL` y alarma);
  expansivas `503 JOURNAL_UNAVAILABLE` sin empezar; borrado `503` sin empezar.
- **`/me/bootstrap` se amplía de forma aditiva.** Cuidado con los discriminadores del parser del cliente (un campo nuevo
  ya rompió un cliente que elegía tipo por presencia de clave). Cada pieza que añada un campo comprueba que ningún
  `fromJson` discrimina por esa clave `[A VERIFICAR]`.
- **Tablas nuevas que referencian `app_user`** entran en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`
  (ADR §10).
- **Acciones de auditoría nuevas** como tupla literal con el nombre que busca la prueba de arquitectura (ADR §10). Si
  `audit_event.action` tiene `CHECK` en base, la migración de la entrega la amplía `[A VERIFICAR]`.
- **UI:** toda pieza `C-n` cumple `docs/architecture/ui-feedback-guide.md` §3 (respuesta ≤ 100 ms, error persistente,
  esperas que no parecen fallos, `disableAnimations` y `reduceMotion`). Fidelidad 1:1 con el HTML del marco, no con un
  resumen.

---

## 1. M24a-1a · Cimientos de seguridad y cambiar la propia contraseña

### 1.1 Alcance

**Entra:**

- `app_user.subject_digest` y `digest_key_version` (H1), con índice único y el disparador completo de N3.
- Cálculo del digest al **crear** usuario en los caminos que existen hoy: bootstrap del Owner y `melora create-user`
  (el registro por invitación lo añade M24a-3).
- Relleno idempotente de las cuentas existentes en la preparación de `api`, antes de servir tráfico.
- Diario de seguridad completo según ADR §6: tablas espejo, formato `v: 1`, contador único, escritor único,
  comprobación previa (B1), vaciado ordenado (B2) al commit / al arrancar / periódico, checkpoint con MAC (D-90),
  señal S4 al arrancar y alarma de salud con pendientes.
- `journal_initialized` en la primera escritura.
- El break-glass escribe `credential_changed` con `via: "break_glass"`. Carga el llavero **verificado** y, dentro de
  su transacción y antes de escribir en el diario, rellena el digest del Owner si le falta (0055 aplicada y `api`
  parada antes del relleno). Sin llavero verificable **se niega** con código 2 y no cambia nada (ADR-0039 B1; `api`
  tampoco arrancaría). Se ejecuta en el servicio `api`: `docker compose exec api melora break-glass`. Es el único
  que monta `/keyring` y `/data/instance` en escritura y corre como el usuario `melora` de la imagen; con
  `exec -u root` el `journal.jsonl` quedaría con otro dueño y `api` no podría escribirlo.
- `POST /api/v1/me/password` (primer escritor desde la API) y la pantalla «Change password».

**No entra:** email, nombre visible, avatar, 2FA (M24a-1b); aviso inmediato a otros dispositivos con `session.revoked`
y cierre del stream (B4, M24a-2: aquí las demás sesiones caen por el mecanismo actual, ver §1.6); la validación
completa del checkpoint y la reconciliación (M25); `credential_state` (M25); los tipos de diario de otras entregas.

### 1.2 Migraciones

**`0055_user_subject_digest`** `[ADR §1 H1, N3]`

- `app_user.subject_digest bytea NULL` (CHECK `octet_length = 32`) y `app_user.digest_key_version integer NULL`
  (`>= 1`). **Verificado en S1:** es el mismo formato que `user_tombstone.subject_digest` (`0007:311-319`): bytes crudos
  de `compute_subject_digest`, en `audit/tombstone.py:86`. Tiene que ser idéntico, porque M24a-5 lo lee de aquí.
- `CHECK ((subject_digest IS NULL) = (digest_key_version IS NULL))`.
- Índice único sobre `subject_digest` (los `NULL` del periodo de relleno no chocan).
- Disparador `BEFORE INSERT OR UPDATE OF subject_digest, digest_key_version` en función `SECURITY DEFINER` propiedad de
  `melora_owner`, con `SET search_path = pg_catalog, pg_temp`, todo calificado `public.`, `REVOKE ALL … FROM PUBLIC`:
  - `INSERT`: exige ambos no nulos; rechaza si el digest existe en `public.user_tombstone`.
  - `UPDATE`: sólo admite `NULL → valor` en las **dos** columnas a la vez; rechaza `valor → NULL`, cualquier cambio de
    un valor escrito (también sólo la versión) y un digest que exista en `user_tombstone`.
  - Errores con `SQLSTATE` y mensaje estables (la pieza los fija y la prueba los compara).
- `downgrade`: quita disparador, función, índice y columnas.

**`0056_security_journal`** `[ADR §6]`

- `security_journal_state`: fila única (`id boolean PK DEFAULT true CHECK (id)`), `instance_id uuid NOT NULL`,
  `journal_generation bigint NOT NULL DEFAULT 0`. La migración inserta la fila con un `instance_id` `[A VERIFICAR]`: si
  ya existe un `instance_id` de instancia en otra tabla o en el llavero (ADR-0004 §8.2), se usa ése; no se inventan dos.
- `security_journal_entry(generation bigint PK, kind text NOT NULL CHECK IN _JOURNAL_KINDS, subject_digest bytea NULL (32 bytes, como app_user),
  digest_key_version integer NULL, tombstone_id uuid NULL REFERENCES user_tombstone, payload jsonb NOT NULL,
  at timestamptz NOT NULL, journaled_at timestamptz NULL)`.
  - `_JOURNAL_KINDS` como tupla literal con **nueve** valores: los ocho de ADR §6 (`journal_initialized`,
    `user_deleted`, `user_disabled`, `user_enabled`, `role_changed`, `permissions_changed`, `owner_transferred`,
    `credential_changed`) **más `tombstones_overridden`**, que ADR §6 mantiene vivo para la restauración histórica
    (ADR-0004). Se declaran todos ya, aunque 1a sólo escriba dos: el formato es append-only y se fija una vez (D-105).
    `external_account_unlinked` **no** entra (ADR §6: lo añade M25 con su lector, y M25 ampliará el `CHECK` en una
    migración propia).
  - `subject_digest` nulo sólo en `journal_initialized` (`CHECK`).
  - Índice parcial `WHERE journaled_at IS NULL` para el vaciado.
- GRANT a `melora_app`: `SELECT, INSERT` en ambas; `UPDATE (journaled_at)` en `security_journal_entry`;
  `UPDATE (journal_generation)` en `security_journal_state`. Worker: ninguno.

### 1.3 Diseño del servidor

**Módulo de plataforma, escritor único `[ADR §6]`:** `S:platform/security_journal/` (`writer.py`, `format.py`,
`checkpoint.py`) `[PROPIO]` el nombre. Ningún otro módulo inserta en `security_journal_entry`, actualiza
`security_journal_state` ni abre `journal.jsonl`; lo vigila una prueba de arquitectura.

API interna mínima `[PROPIO]`:

```text
preflight(kind_class)            -> None | JournalUnavailable     # B1: diario escribible y k_tombstone disponible
stage(conn, kind, payload, user_id=None, tombstone_id=None) -> generation
                                  # dentro de la transacción del llamante, el ÚLTIMO bloqueo:
                                  # SELECT … FOR UPDATE de security_journal_state; += 1; INSERT del espejo.
                                  # user_id sólo es None en journal_initialized. El subject_digest se LEE de
                                  # public.app_user (nunca un parámetro); en user_deleted, del tombstone.
flush()                           # tras el commit: lock exclusivo del fichero, vacía TODAS las pendientes en orden
```

- **`kind_class`** clasifica cada operación como `restrictive`, `expansive` o `deletion` con una tabla declarada en el
  propio módulo, para que B1 no dependa de cada llamante.
- **Formato `v:1`:** `{"v":1,"kind","instance_id","generation","at","subject_digest","digest_key_version","payload",
  "prev","sha256"}`. Serialización canónica `[A VERIFICAR]` la que fije la pieza (claves ordenadas, sin espacios,
  UTF-8); `sha256` sobre la línea sin el propio campo `sha256`; `prev` = `sha256` de la línea anterior, y de la primera
  una constante de 64 ceros `[PROPIO]`.
- **Vaciado (B2):** con `flock` exclusivo puesto, lee pendientes por `generation` ascendente; se detiene en el primer
  hueco (`generation` esperada ≠ siguiente fila); anexa con `O_APPEND` + `fsync` y marca `journaled_at` fila a fila.
  Tras vaciar, escribe el checkpoint.
- **Checkpoint (D-90):** `{last_generation, last_sha256, mac}` con MAC por clave derivada del llavero
  `[A VERIFICAR]` el mecanismo de derivación existente; escritura atómica (temporal + `rename`) en el volumen `keyring`.
- **Al arrancar `api`** (preparación, antes de servir), en este orden: relleno del digest → señal S4 (si el espejo dice
  que el diario existe —`journal_generation > 0`— y el fichero falta, es ilegible o su `instance_id` no coincide: **no
  arranca**) → `journal_initialized` si `journal_generation = 0` → vaciado de pendientes. Periódicamente
  `[SUPOSICIÓN: cada 60 s]` otro vaciado.
  **Tal como se implementó (S5 y F1a, aceptado en la revisión L2 y en H1):**
  - Con `journal_generation > 0`, la ausencia del fichero sólo se tolera si ninguna fila del espejo tiene `journaled_at`,
    es decir, si nunca se anexó nada. Ese es el único hueco legítimo, el de un primer vaciado que falló, y el vaciado lo
    repone desde el espejo. Depende de que nunca se borren filas del espejo: una futura retención tiene que revisarlo.
  - S4 también se niega a arrancar si la última generación del fichero supera `journal_generation`, que es el caso de
    una base restaurada desde una copia anterior.
  - Si la cola está truncada o corrupta, `api` no arranca: es un fallo cerrado. La recuperación es manual. Hay que
    guardar una copia del fichero, recortar la última línea incompleta y arrancar. Las pendientes se reanexan desde el
    espejo. Se documentará en la guía de operación de M25.
- **Alarma de salud:** con pendientes o con la comprobación previa fallida, la salud lo refleja `[A VERIFICAR]` en el
  mecanismo de salud existente (`/healthz` o estado de admin), sin datos de usuario.
- **Dos `api`:** el relleno y `journal_initialized` son idempotentes ante dos procesos (el segundo `journal_initialized`
  se evita con el `FOR UPDATE` del contador y la comprobación de `generation = 0` dentro de él).

**Relleno del digest:** `UPDATE public.app_user SET subject_digest = $d, digest_key_version = $v WHERE user_id = $u AND
subject_digest IS NULL`, una fila cada vez, con el HMAC de `k_tombstone` del llavero. Repetido o concurrente no cambia
nada ni falla (el valor es determinista y el disparador admite sólo `NULL → valor`).

**Creación de usuarios:** bootstrap del Owner y `create-user` calculan el digest antes del `INSERT` (el disparador lo
exige). Una única función de cálculo, compartida con el relleno.

**Break-glass:** dentro de su transacción actual, `stage(..., "credential_changed", {"via":"break_glass"}, user_id)`, y
`flush()` tras el commit. Clase `restrictive` (cambio de credencial). `[A VERIFICAR]` que la CLI corre en el contenedor
`api`, con el volumen `instance` en escritura; si no, documentarlo como el caso B1.

### 1.4 Contrato: `POST /api/v1/me/password` `[ADR §5]`

| | |
|---|---|
| Permiso | sesión válida (cualquier rol) |
| Petición | `{ "current_password": str, "new_password": str }` |
| `204` | contraseña cambiada; la sesión actual sigue; las demás quedan revocadas |
| `400 PASSWORD_POLICY` | la nueva no cumple la política (longitud y lista de denegación existentes `[A VERIFICAR]`: el «At least 12 characters» del marco 10 tiene que ser la política real de ADR-0006 §4, no un número nuevo) |
| `403 INVALID_CURRENT_PASSWORD` | la actual no coincide (§0.3: nunca `401`) |
| `429` | límite **por cuenta**. **Tal como se implementó (S7, aceptado en H5/B1):** el login no tiene un límite duro por cuenta, sólo un retardo progresivo, así que se usa un contador propio de 5/min por cuenta, del tipo del de `/auth/reauth`. Cuenta **todos** los intentos y no sólo los fallidos. Además hay un límite de 5/min por IP. ADR-0039 §5 queda enmendado en este punto |

Orden:

1. Fuera de transacción: política de la nueva (si falla, `400` sin Argon2); verificación de la actual con el coste de
   ADR-0006 §4; hash Argon2 de la nueva. `preflight` del diario (restrictiva: si falla, sigue y lo anota).
2. Transacción: `FOR UPDATE` de la fila `app_user` propia → guarda el hash → sella `session.reauth_at` de la sesión
   actual → revoca **todas las demás** sesiones y sus familias de refresh, con el `reason_code` de revocación existente
   `[A VERIFICAR]` (propuesta `password_changed`) → audita `users.password.changed` (sin valores) → `stage(…,
   "credential_changed", {"via":"self"}, user_id)` → commit.
3. `flush()`.

Acción de auditoría nueva: `users.password.changed` (las demás de ADR §10 entran con su entrega).

### 1.5 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1** | server | Migración 0055 + disparador + pruebas unitarias del disparador | — |
| **S2** | server | Función única de cálculo del digest; uso en bootstrap y `create-user`; relleno al arrancar | S1 |
| **S3** | server | Migración 0056 + `format.py` (línea `v:1`, encadenado, canónica) con unitarias de formato | S1 |
| **S4** | server | `writer.py`: `preflight`, `stage`, `flush` (B2), clases B1, prueba de arquitectura de escritor único | S3 |
| **S5** | server | Arranque: señal S4, `journal_initialized`, vaciado periódico y checkpoint (D-90) | S4 |
| **S6** | server | Alarma de salud con pendientes / `preflight` fallido; break-glass escribe `credential_changed` | S5 |
| **S7** | server | `POST /me/password` | S2, S4 |
| **I1** | test-verifier | Disparador N3 contra base real: todos los casos de §1.7 incluidos dos rellenos concurrentes | S1, S2 |
| **I2** | test-verifier | Diario: dos escritores con commits cruzados (B2), dos operaciones cruzadas sin interbloqueo (N5), S4 al arrancar | S5 |
| **I3** | test-verifier | `/me/password` extremo a extremo: sesiones, `reauth_at`, auditoría, línea del diario, B1 con diario no escribible | S6, S7 |
| **C1** | client | Pantalla «Change password» (marcos 10 / D10) conectada a la ruta; tras el éxito, aviso y vuelta | S7 |

### 1.6 Criterios de aceptación (emulador)

1. En «Your account» (09 / D09) → «Change password» (10 / D10): con la actual errónea, el error queda bajo el campo y
   no se cierra nada; con política incumplida, el texto de la política; con todo bien, «Saving…» y confirmación visible.
2. Con dos sesiones abiertas (emulador + escritorio), cambiar desde una: la otra vuelve al login **en su siguiente
   petición** o, como mucho, a los 30 s de la revalidación de `/events`. El aviso inmediato llega en M24a-2 (dicho al
   owner en el paquete de prueba, para que no lo cuente como fallo).
3. La sesión desde la que se cambió sigue dentro y puede, sin reautenticarse, hacer una acción que pida reauth reciente.
4. Inicio de sesión con la contraseña nueva funciona; con la antigua, no.
5. Infraestructura (lo mide el orquestador y lo reporta): `journal.jsonl` existe con `journal_initialized` y una línea
   `credential_changed` sin user_id, username, email ni hash; el checkpoint existe; todas las cuentas tienen digest.

### 1.7 Pruebas obligatorias

- **N3:** fallan cambiar el digest, ponerlo a `NULL`, cambiar sólo la versión, poner sólo una de las dos columnas,
  insertar un usuario sin digest y rellenar o insertar con un digest que ya tiene tombstone. Dos rellenos concurrentes no
  fallan y dejan el mismo valor. Mutación obligatoria: quitar una rama del disparador pone su prueba en rojo (pegar la
  salida).
- El digest calculado al crear coincide con el que `user_deletion.py` escribe en el tombstone del mismo usuario.
- **Escritor único:** prueba de arquitectura que falla si otro módulo nombra `security_journal_entry`,
  `security_journal_state` o `journal.jsonl`.
- **B2:** dos escritores concurrentes con commits cruzados (7 y 8 llegan al bloqueo al revés) → fichero en orden, sin
  huecos ni duplicados, cadena `prev` válida. Un hueco por transacción abierta detiene el vaciado y lo reanuda después.
- **N5:** dos operaciones de seguridad cruzadas sobre usuarios distintos no interbloquean (con tiempo límite).
- **B1:** con el diario no escribible, `/me/password` sigue, deja `journaled_at = NULL` y levanta la alarma; al
  repararlo, el vaciado lo anexa.
- **S4:** espejo con generación > 0 y fichero ausente / de otra instancia → `api` no arranca.
- **Formato:** ninguna línea contiene user_id, username, email, contraseña ni hash (prueba sobre las líneas generadas).
- `/me/password`: actual errónea no cambia nada ni revoca; política incumplida no calcula Argon2 (espía sobre el hash);
  las demás sesiones revocadas y la actual no; `reauth_at` sellado; `429` tras el tope por cuenta.

### 1.8 Marcos

`10`, `D10`; el acceso desde `09` / `D09` (sólo la fila «Change password»; el resto de 09/D09 en 1b).

---

## 2. M24a-1b · Resto de «Tu cuenta»: email, nombre visible, avatar, 2FA

### 2.1 Alcance

**Entra:** email opcional y su cambio con contraseña; nombre visible; avatar con su procesado (B8); fila 2FA «Coming
soon» deshabilitada `[OWNER D-328.8]`; la pantalla «Your account» completa (09 / D09) con datos reales.

**No entra:** verificar el email (sin SMTP, D-06/D-75; la UI no lo presenta como verificado); login por email; 2FA real;
avatares de otros usuarios en la ficha de admin (llega con M24a-2, que sólo consume la ruta de lectura de aquí).

«Sign out everywhere» ya es real (`TS` Cliente). Las filas «Private session» y «Use my history» del grupo Privacy
`[A VERIFICAR]` contra `/me/personalization/settings`: si existen, se conectan sin cambiar el servidor; si no, quedan
fuera y van a §9.

### 2.2 Migraciones

**`0058_app_user_email_optional`** `[ADR §5, OWNER D-331.4]`: `email` pasa a `NULL`; único cuando existe. `[A VERIFICAR]`
si el índice de `0002:49,63` ya es sobre `lower(email)`: si lo es, basta con quitar `NOT NULL` (los `NULL` no chocan en
un índice único); si no, se sustituye por uno único sobre `lower(email)`, comprobando antes que no hay duplicados por
mayúsculas. El bootstrap del Owner sigue exigiendo `MELORA_OWNER_EMAIL`.

**`0059_user_avatar`** `[ADR §9]`: `user_avatar(user_id uuid PK REFERENCES app_user, file_key text NOT NULL UNIQUE,
content_type text NOT NULL CHECK IN ('image/jpeg','image/png'), width int, height int, bytes int, updated_at
timestamptz)`; `CHECK` del alfabeto y longitud de `file_key`. GRANT `S/I/U/D` a `melora_app`, nada al worker. Entra en
`USER_SCOPED_TABLES` y en el `TRUNCATE` de `test_owner_bootstrap.py`.

### 2.3 Contratos

| Ruta | Permiso | Petición | Respuestas |
|---|---|---|---|
| `PATCH /api/v1/me/email` `[ADR §5]` | sesión | `{ current_password, email: str \| null }` (`null` o `""` vacía) | `204`; `400 EMAIL_INVALID` (sintaxis y longitud); `403 INVALID_CURRENT_PASSWORD`; `409 EMAIL_TAKEN`; `429` como §1.4 |
| `PATCH /api/v1/me/profile` `[ADR §5]` | sesión | `{ display_name: str \| null }` (recortado, 1..`[SUPOSICIÓN: 64]`, sin caracteres de control; `null` vuelve a mostrar el username) | `204`; `400 DISPLAY_NAME_INVALID` |
| `PUT /api/v1/me/avatar` `[PROPIO]` | sesión | cuerpo binario; el `Content-Type` no decide el tipo | `200 { avatar_version }`; `413 AVATAR_TOO_LARGE`; `415 AVATAR_UNSUPPORTED`; `422 AVATAR_TOO_MANY_PIXELS` |
| `DELETE /api/v1/me/avatar` `[PROPIO]` | sesión | — | `204` (idempotente) |
| `GET /api/v1/me/avatar` `[PROPIO]` | sesión | — | `200` imagen; `404` |
| `GET /api/v1/users/{user_id}/avatar` `[PROPIO]` | `users.read` (o el propio) | — | `200` imagen; `404` también cuando falta el permiso (403 ≡ 404, B8) |

- Email: la actual sella `reauth_at` como en §1.4; **no** revoca sesiones; audita `users.email.changed` con
  `{"field":"email","changed":true}`; no va al diario.
- Perfil: sin reautenticación; audita `users.profile.changed` sin valores.
- Avatar (B8): límite de 2 MB **al leer** el cuerpo; tipo por contenido (PNG/JPEG, un fotograma); píxeles desde la
  cabecera **antes** de `load()` (tope `[SUPOSICIÓN: 40 MP]`); decodificación bajo el semáforo `image_cpu` con Pillow;
  `exif_transpose`, recorte cuadrado centrado, 512 px, recodificación (JPEG salvo PNG con transparencia `[PROPIO]`);
  escritura atómica con temporal propio dentro de `/data/artwork/avatars/`; `file_key` aleatorio validado antes de
  componer rutas; fichero viejo borrado **tras el commit**; barrido periódico de huérfanos `[A VERIFICAR]` en qué
  trabajo periódico de `api` cuelga (el worker monta `artwork` en sólo lectura `[A VERIFICAR]`). Respuestas con
  `X-Content-Type-Options: nosniff`, `Cache-Control: private`. Auditoría: `users.profile.changed` con
  `{"field":"avatar"}` `[PROPIO]`.
- `/me/bootstrap` gana `display_name`, `email` (nulable) y `avatar_version` (nulable) `[PROPIO]`, aditivos (§0.3).

### 2.4 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1** | server | 0058 + `PATCH /me/email` | 1a S7 (patrón de contraseña actual) |
| **S2** | server | `PATCH /me/profile` + campos en `/me/bootstrap` | — |
| **S3** | server | 0059 + procesado del avatar (módulo puro, unitarias con imágenes hostiles) | — |
| **S4** | server | Rutas de avatar, borrado tras commit, barrido de huérfanos | S3 |
| **I1** | test-verifier | Email (único, nulos, mayúsculas), perfil, avatar extremo a extremo y 403≡404 | S1-S4 |
| **C1** | client | «Your account» (09 / D09) real: cabecera con avatar/nombre/rol, email, contraseña (de 1a), 2FA «Coming soon» deshabilitada, privacidad según §2.1 | S2 |
| **C2** | client | «Change email» (09b / D09b), con error persistente | S1 |
| **C3** | client | Editar perfil (nombre + avatar) desde «Edit» `[SUPOSICIÓN: sin marco]` | S2, S4 |

### 2.5 Criterios de aceptación (emulador)

1. «Your account» muestra el nombre visible (o el username), el rol, el email o «Add email» si no hay, y el avatar o su
   inicial; idéntico a 09 / D09.
2. Cambiar el email con contraseña errónea: «Wrong password.» bajo el campo y el aviso persistente de 09b; nada cambia y
   la sesión sigue. Con la buena: el email nuevo se ve al volver. Vaciarlo funciona. Usar uno de otro usuario (aunque
   cambie de mayúsculas) da error claro.
3. Subir una foto del móvil (con EXIF de orientación): aparece derecha y cuadrada; un fichero de más de 2 MB o que no es
   imagen da error claro y no cambia el avatar. Quitarla vuelve a la inicial.
4. La fila 2FA se ve y no hace nada al pulsarla (sin navegación ni diálogo `[PROPIO]`).
5. Cambiar el nombre visible se ve en «Your account» y en la cabecera.

### 2.6 Pruebas obligatorias

B8 completo: más de 2 MB cortado en lectura (no tras leer todo); PNG con cabecera JPEG y al revés; GIF/WebP/APNG/
multifotograma rechazados; bomba de descompresión rechazada **sin** `load()` (espía); EXIF/GPS ausente en la salida;
`file_key` con `../` rechazado antes de componer ruta; la ruta de carátulas no sirve `avatars/`; 403≡404. Email: nulos
múltiples admitidos, duplicado por mayúsculas rechazado, contraseña errónea no cambia nada y responde `403`, no `401`.
`user_avatar` en `USER_SCOPED_TABLES` (la prueba de deriva existente lo exige).

### 2.7 Marcos

`09`, `09b`, `D09`, `D09b`.

---

## 3. M24a-2 · Usuarios: lista, ficha, estado, rol, concesiones, eventos y auditoría

### 3.1 Alcance

**Entra:** lista y ficha reales (fuera `mock_admin.dart` para Users y el «3 accounts · 1 invite pending»);
desactivar/reactivar; cambio de rol `listener ↔ admin`; concesiones retirables (conjunto cerrado, B3); reglas de
`canActOn` de ADR §8; eventos `account.permissions_changed`, `account.status_changed`, `session.revoked` por `pg_notify`
y **cierre inmediato del stream `/events`** (B4) — también para las revocaciones de 1a y de «Sign out everywhere»;
pantalla de auditoría sobre el `GET /admin/audit` existente; diario: `user_disabled`, `user_enabled`, `role_changed`,
`permissions_changed`.

**No entra:** sección «Pending invites» (M24a-3: en 2 la lista se pinta sin esa sección); botones «Reset password»,
«Delete user» y «Make owner» (se pintan deshabilitados con motivo «Not available yet» `[SUPOSICIÓN]`, o se ocultan,
hasta su entrega); revocación de invitaciones y resets al desactivar o cambiar rol (A3/A4: la añaden M24a-3 y M24a-4
sobre estas mismas operaciones, porque sus tablas no existen aún); Queue, Storage y Providers del mock de admin.

### 3.2 Migración

**`0060_permission_grant_writes`** `[ADR §1, §8]`: `INSERT, DELETE` de `melora_app` en `user_permission_grant`.
`[A VERIFICAR]` la semántica de la tabla de `0005:84-95` (si guarda concesiones o retiradas) antes de fijar el contrato
de §3.3; la API expone siempre el **conjunto retirado** que usa el diario.

### 3.3 Contratos `[PROPIO las rutas, ADR §8 las reglas]`

| Ruta | Permiso | Petición / respuesta | Errores |
|---|---|---|---|
| `GET /api/v1/admin/users` | `users.read` | `200 { users: [{ user_id, username, display_name, role, status, last_seen_at, avatar_version, is_self }] }`, orden de 01/D01 `[A VERIFICAR]` en el marco | `403` |
| `GET /api/v1/admin/users/{id}` | `users.read` | `200 { …lo anterior, created_at, email, revoked_permissions: [...], revocable_permissions: [...], actions: { disable, enable, change_role, edit_permissions, reset_password, delete, make_owner } }`, cada acción `{ allowed: bool, reason: code \| null }` | `404` |
| `POST /api/v1/admin/users/{id}/disable` | `users.manage` | `204` | reglas B3 |
| `POST /api/v1/admin/users/{id}/enable` | `users.manage` | `204` | reglas B3; `503 JOURNAL_UNAVAILABLE` |
| `PUT /api/v1/admin/users/{id}/role` | `users.roles.assign` (y `users.roles.assign.admin` para `admin`) | `{ role: "listener" \| "admin" }` → `204` | `400 ROLE_NOT_ASSIGNABLE` (`owner`); B3; `503` si asciende |
| `PUT /api/v1/admin/users/{id}/permissions` | `users.manage` | `{ revoked: [perm…] }` conjunto completo → `204` | `400 PERMISSION_NOT_REVOCABLE`; `403 PERMISSION_NOT_HELD`; `503` si concede |

- **`actions` en la ficha** permite pintar «deshabilitado con motivo» (05b / D05b, `[OWNER D-328.2]`) sin duplicar las
  reglas en el cliente. El servidor las vuelve a aplicar al ejecutar (D-05).
- **Motivos estables** `[PROPIO]`: `TARGET_IS_SELF`, `TARGET_IS_OWNER`, `TARGET_IS_PEER_ADMIN`, `ROLE_NOT_ASSIGNABLE`,
  `PERMISSION_NOT_REVOCABLE`, `PERMISSION_NOT_HELD`, `TARGET_DISABLED`, `MISSING_PERMISSION`.
- **Transacción** (N5): `FOR UPDATE` de actor y objetivo en orden de `id` → cambio → `permissions_version += 1` →
  desactivar revoca **todas** las sesiones del objetivo → auditoría (`users.disable`, `users.enable`,
  `users.role.change`, `users.permissions.change`, sin valores sensibles) → `stage` del diario (el último) →
  `pg_notify` → commit → `flush`.
- **Clases B1:** desactivar, degradar y retirar = restrictivas; reactivar, ascender y conceder = expansivas.
- **Eventos (ADR §7):** `account.permissions_changed { permissions_version }`, `account.status_changed { status:
  "disabled" }`, `session.revoked { session_id, reason_code }`, por `pg_notify` dentro de la transacción, con el patrón
  de `library/playlist_import_notify.py` y `realtime/listener.py`. Cada `api` que los recibe entrega y **cierra** los
  streams de las sesiones afectadas; tras `permissions_changed` cierra el stream para que el cliente lo reabra (ADR-0009
  §3). La revalidación de 30 s se queda como red.
- **Auditoría (11 / D11):** se usa `GET /admin/audit` tal cual; si el marco pide un filtro o campo que la ruta no da,
  `[A VERIFICAR]` y se añade de forma aditiva en S7.

### 3.4 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1** | server | `canActOn` ampliado (ADR §8) + conjunto cerrado de concesiones + tabla de `actions`; unitarias negativas, una por regla | — |
| **S2** | server | `GET /admin/users` y `GET /admin/users/{id}` | S1 |
| **S3** | server | `disable` / `enable` con diario y revocación de sesiones | S1, 1a |
| **S4** | server | 0060 + `role` y `permissions` con diario | S1, 1a |
| **S5** | server | Emisión de `account.*` y `session.revoked` por `pg_notify` en todas las operaciones (2, `/me/password`, `/me/sessions`) | S3, S4 |
| **S6** | server | Recepción en cada `api` y cierre de los streams `/events` afectados (B4) | S5 |
| **S7** | server | Ajustes de `GET /admin/audit` si los pide 11 / D11 (puede quedar vacía) | — |
| **I1** | test-verifier | Operaciones extremo a extremo: B3 negativas con su `code`, diario, `permissions_version`, B1 | S3, S4 |
| **I2** | test-verifier | B4: tras desactivar, el stream se cierra muy por debajo de 30 s; con dos `api` | S6 |
| **C1** | client | Lista de usuarios real (01 / D01, sección Accounts) | S2 |
| **C2** | client | Ficha de usuario (05 / 05b / D05 / D05b) con estado, rol, concesiones y acciones deshabilitadas con motivo | S2-S4 |
| **C3** | client | Reacción a eventos: relee `/me/bootstrap`, rehace menús; desactivado → «Authentication required» con texto de cuenta desactivada; `session.revoked` propia → login | S5 |
| **C4** | client | Pantalla de auditoría (11 / D11) | S7 |

### 3.5 Criterios de aceptación (emulador)

1. Como Owner, la lista muestra los usuarios reales; la ficha de un Listener permite desactivar, reactivar, ascender y
   retirar `downloads.request`.
2. Con el Listener conectado en otro dispositivo: desactivarlo lo saca **al momento** con el texto de cuenta
   desactivada; retirarle la descarga hace desaparecer la acción de descargar sin reiniciar; ascenderlo hace aparecer
   Administration.
3. Como Admin, la ficha de otro Admin y la del Owner muestran las acciones deshabilitadas con su motivo (05b / D05b); la
   propia ficha no ofrece acciones administrativas.
4. Cambiar la contraseña (1a) en un dispositivo saca al otro **al momento**.
5. La auditoría lista las acciones de este milestone en orden, sin emails ni contraseñas.

### 3.6 Pruebas obligatorias

Negativas B3, una por regla y con su `code`: actor sobre sí mismo (rol, desactivar, concesiones); cambiar rol a
`owner` o desde `owner`; Admin sobre Admin; Admin sobre Owner; desactivar al Owner; conceder o retirar una concesión
que el Admin no tiene; una concesión fuera del conjunto cerrado. Mutación por regla obligatoria. B1: con el diario caído,
desactivar sigue y reactivar da `503`. B4 con tiempo medido. `test_the_application_role_cannot_pseudonymize_at_all`
sigue verde con 0060.

### 3.7 Marcos

`01` y `D01` (sección Accounts), `05`, `05b`, `D05`, `D05b`, `11`, `D11`.

---

## 4. M24a-3 · Invitaciones

### 4.1 Alcance

**Entra:** tabla `invitation`; crear, listar pendientes, ver y revocar; `POST /invitations/preview` y
`POST /auth/register` (rutas públicas); página `GET /invite/{código}` sin base (W1, W2); `MELORA_PUBLIC_URL` opcional y
`client_base_url` estricto (B5); A4 (emisor revalidado en `register` y revocación al desactivar/degradar, que se añade a
las operaciones de M24a-2); N2 (exención sólo de códigos canjeables, código antes de Argon2, tope de 10 fallos); N4
(`preview` revalida al emisor); el digest al crear (H1); purga de terminales a 30 días en el worker; la pantalla de
registro en la app (04) que acepta el código o el enlace; documentación de `MELORA_PUBLIC_URL` en la guía de despliegue
(no en el `.env` del owner, D-329.2).

**No entra:** SMTP; alta directa por la app (D-328.1); W3 (retirada, D-332.1); `max_uses > 1` por la API.

### 4.2 Migración

**`0062_invitation`** con las columnas de ADR §2 (`id`, `code_hash` único, `offered_role` CHECK `listener|admin`,
`created_by_user_id` y `redeemed_by_user_id` `ON DELETE CASCADE`, `created_at`, `expires_at`, `max_uses` = 1, `uses`
con `CHECK uses <= max_uses`, `failed_attempts`, `revoked_at`, `link_base_url`, `redeemed_at`). GRANT `S/I/U/D` a
`melora_app`; `S, DELETE` al worker. **No** entra en `USER_SCOPED_TABLES` (excepción documentada en ADR §2). Al
`TRUNCATE` de `test_owner_bootstrap.py`.

### 4.3 Contratos

| Ruta | Permiso / límite | Petición | Respuesta / errores |
|---|---|---|---|
| `POST /api/v1/admin/invitations` | `invitations.manage`; `admin` sólo si Owner | `{ role, expires_in_days, client_base_url }` (opciones `[SUPOSICIÓN]` §9.6) | `201 { id, code, link, expires_at, role }` — **única vez** que sale el código; `400 BASE_URL_INVALID`; `403 ROLE_NOT_OFFERABLE`; `503 JOURNAL_UNAVAILABLE` `[SUPOSICIÓN]` (extensión: ADR §6 no lista la creación entre las expansivas) |
| `GET /api/v1/admin/invitations` | `invitations.manage` | — | `200 { invitations: [{ id, role, created_by, created_at, expires_at, link_base_url }] }` sólo pendientes (D-328.1) |
| `DELETE /api/v1/admin/invitations/{id}` | `invitations.manage`; las propias, o cualquiera si Owner `[A VERIFICAR ADR-0006]` | — | `204`; `404` |
| `POST /api/v1/invitations/preview` | público, 10/min IP | `{ code }` | `200 { valid, server_name?, offered_role?, inviter_display_name?, reason? }` según ADR §2 |
| `POST /api/v1/auth/register` | público; **5/min IP para toda petición** (como login) **y además** 5/h IP para los intentos con código no canjeable (exentos sólo los canjeables). Cada intento con código canjeable reserva un fallo **antes** de Argon2, así que un código no paga más de `MELORA_INVITATION_MAX_FAILED_ATTEMPTS` hashes ni en paralelo (auditoría M1, D-338) | `{ code, username, password, device… }` | igual que `/auth/login`; error genérico de código; `409 USERNAME_TAKEN`; `400 PASSWORD_POLICY` (sólo con código canjeable, que ya se comprobó) |
| `GET /invite/{código}` | público, 30/min IP | — | HTML sin base ni JS (ADR §2, B6) |

- **Forma exacta, fijada por el orquestador antes de S3, C1 y C2 (2026-11-07):**
  - Creación:
    - `201`: `{ id, code, link, expires_at, role, link_uses_public_url }`.
      - `code` va ya formateado con guiones.
      - `link_uses_public_url` es `true` si el enlace salió de `MELORA_PUBLIC_URL`. Lo necesita la app para elegir
        entre D02b y D02c («Link uses this server address: …»).
    - `role` es `listener` o `admin`; en la petición, `expires_in_days` es `1`, `7` o `30` (D-334.3).
  - Lista: `{ invitations: [{ id, role, created_by: { user_id, display_name }, created_at, expires_at,
    link_base_url }] }`, ordenada por `created_at` descendente.
    - Un Admin sólo ve las suyas; el Owner las ve todas.
  - Errores:
    - `400 invitations.base_url_invalid`;
    - `403 invitations.role_not_offerable`;
    - `503 journal.unavailable`;
    - `404 invitations.not_found` al revocar una que no existe, ya no está pendiente o no es suya.
  - `register`:
    - Éxito: `200`, con el mismo cuerpo que `/auth/login`.
    - Errores:
      - `400 auth.invitation_invalid`, genérico: no existe, caducada, revocada, usada o emisor sin autoridad. Nunca dice
        cuál de ellas.
      - `400 auth.username_invalid`, cuando no cumple `validate_username` (`identity/account_rules.py`): 1-64 de
        letras, dígitos, `.`, `_` y `-`, y no sólo dígitos.
      - `409 auth.username_taken`.
      - `400 auth.password_policy`, el mismo código y forma que `POST /me/password`.
      - `429`, con la forma de límite existente.
      - `503 journal.unavailable`.
    - Los tres de `username` y contraseña sólo salen con un código canjeable (N2).
  - Auditoría (familia `invitations` en el filtro de M24a-2 S7):
    - `invitations.create`: actor, quien invita; `change_summary { role }`.
    - `invitations.revoke`: `change_summary { role, cause }`. `cause` es una de estas, con su actor:
      - `manual`: quien revoca;
      - `issuer_lost_authority`: el admin que desactivó o degradó al emisor (A4);
      - `failed_attempts`: actor `system` (N2).
    - `invitations.redeem`: actor, el usuario recién creado; `target_user`, ese mismo usuario; `change_summary { role }`.
    - En las tres, `resource` es `{ type: "invite", id: <id de la invitación> }`. La app escribe «target invite»
      a partir de `type`.
    - Nunca guardan el código, su hash ni el enlace.
- **Código:** 128 bits CSPRNG, Crockford base32 de 26, mostrado en grupos con guiones `[OWNER D-331.2]`; normalización
  (mayúsculas, sin guiones/espacios, `O→0`, `I/L→1`) antes del SHA-256. Las maquetas pintan 16 caracteres: la UI usa 26.
- **Enlace:** `MELORA_PUBLIC_URL` si está (validada al arrancar, no arranca si es inválida); si no, `client_base_url`
  validada (B5: `http(s)`, sin userinfo/ruta/consulta/fragmento, host acotado, `http` sólo `localhost` o IP privada
  literal sin DNS, longitud acotada); `Host` y `X-Forwarded-*` no intervienen. El cliente manda la dirección que guardó
  al añadir el servidor.
- **`register`:** código por hash y política de la contraseña **antes** de Argon2 (N2); Argon2 fuera de transacción;
  transacción con `FOR UPDATE` del emisor y de la invitación (N5) → A4 (emisor `active`, conserva `invitations.manage`,
  rol actual cubre `offered_role`) → `UPDATE … WHERE uses < max_uses AND revoked_at IS NULL AND expires_at > now()` →
  crea usuario con digest (H1) → auditoría `invitations.redeem` (y `users.create` `[A VERIFICAR]`) → sesión. Clase
  expansiva (`503` si el diario no está) `[ADR §6]`; no escribe tipo de diario propio (§6 no tiene `kind` de alta).
- **Tope N2:** fallo con código canjeable (usuario existente, contraseña rechazada) → `failed_attempts += 1`; al 10 se
  revoca sola con `invitations.revoke`, actor `system`. Configurable `[OWNER D-333]`.
- **A4 en M24a-2:** `disable`, `role` (cuando degrada) y, en M24a-6, el traspaso revocan las invitaciones pendientes del
  usuario en la misma transacción.
- **Página `/invite/{código}`:** muestra «te han invitado», dirección (ADR §4), el código si cumple alfabeto y
  longitud, y los pasos; cabeceras `no-store`, `no-referrer`, `nosniff`, CSP sin scripts con `frame-ancestors 'none'`;
  sin efectos; ruta redactada en todos los registros con sus variantes (barra final, mayúsculas, `%`).
- **Rutas públicas:** `public_endpoints.py`, `test_session_enforcement.py:243-256` y AT-4 ganan exactamente `preview`,
  `register` e `/invite/{código}` en esta entrega.
- **Purga:** trabajo de mantenimiento del worker borra terminales con más de 30 días (D-92).

### 4.4 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1** | server | 0062 + generación/normalización del código (módulo puro, compartido con M24a-4) | — |
| **S2** | server | Validación de `MELORA_PUBLIC_URL` y `client_base_url` (módulo puro, compartido con M24a-4) + arranque | — |
| **S3** | server | Crear / listar / revocar invitación | S1, S2 |
| **S4** | server | `preview` (con N4) y su límite | S3 |
| **S5** | server | `register` núcleo: A4 bajo bloqueo, consumo atómico, alta con digest (H1), sesión | S4, 1a |
| **S6** | server | `register` defensas: exención de cupo sólo con código canjeable, tope de fallos (N2), lista de rutas públicas | S5 |
| **S7** | server | Página `/invite/{código}` + redacción de registros | S2 |
| **S8** | server | Revocación de invitaciones en `disable`/`role` (A4) + purga del worker | S3, M24a-2 |
| **I1** | test-verifier | Ciclo completo y concurrencia: dos `register` con el mismo código, sólo uno gana | S6 |
| **I2** | test-verifier | A4/N4/N2 contra base real y página sin efectos | S6-S8 |
| **C1** | client | Sección «Pending invites» en la lista (01 / D01) y detalle (03 / D03) con revocar | S3 |
| **C2** | client | Diálogo de crear invitación y resultado una sola vez (02 / 02b / D02 / D02b / D02c) | S3 |
| **C3** | client | Pantalla de aceptar invitación (04): pegar código o enlace, `preview`, mensajes por `reason` | S4 |
| **C4** | client | Registro desde 04 hasta sesión iniciada | S6 |

### 4.5 Criterios de aceptación (emulador)

1. Como Owner, crear invitación de Listener: se ve el enlace con `http://10.0.2.2:8000/invite/…` (sin aviso, D02c) y el
   código de 26 en grupos; copiar funciona; al cerrar no se vuelve a ver.
2. Abrir el enlace en el navegador del emulador y de escritorio: página W2 / W1 con el código y los pasos.
3. En la app sin sesión, «Accept invite» con el código o el enlace entero: «joel invited you» y el rol; elegir usuario y
   contraseña entra en la app.
4. El mismo código otra vez: «This invite has expired or was revoked» (o «used») en la app.
5. Revocar una pendiente la quita de la lista y su código deja de valer. Como Admin no se ofrece invitar Admins.
6. Desactivar a un Admin con invitaciones pendientes las revoca.

### 4.6 Pruebas obligatorias

N2: código caducado no exime del cupo; fallo de política no calcula Argon2; el 10.º fallo revoca. A4: emisor
desactivado, degradado o sin `invitations.manage` → `register` falla y `preview` dice `revoked` (N4). Código inexistente
→ `valid:false` sin `reason`. B5: cada regla de validación con un caso negativo (`javascript:`, userinfo, ruta, `http` a
IP pública, IPv6 sin corchetes, longitud). Página: `GET` sin escrituras, cabeceras exactas, código inválido no se
repite, redacción en registros con las tres variantes. Conjunto exacto de rutas públicas.

### 4.7 Marcos

`01` y `D01` (Pending invites), `02`, `02b`, `03`, `04`, `D02`, `D02b`, `D02c`, `D03`, `W1`, `W2`. No hay `D04`: aceptar
invitación en escritorio usa el mismo flujo con el shell de escritorio `[SUPOSICIÓN]`.

---

## 5. M24a-4 · Reset de contraseña por un admin

### 5.1 Alcance

**Entra:** `credential_reset`; emisión desde la ficha; canje público en dos fases (A3, N5); página `GET /reset` con el
código en el fragmento y script fijado por hash (D-332.2); `/reset/{algo}` → 404 genérico y redactado; pantalla de
canje en la app que acepta código o enlace `[OWNER D-333]`; revocación de resets al cambiar rol, desactivar o traspasar
(A3, añadida a M24a-2/6); tope N2 y límite B7; purga a 30 días.

**No entra:** reset del Owner por la API (break-glass por consola, D-328.5); `credential_state` (M25).

### 5.2 Migración

**`0063_credential_reset`** con las columnas de ADR §3. GRANT `S/I/U/D` a `melora_app`; `S, DELETE` al worker. Al
`TRUNCATE` de `test_owner_bootstrap.py`. Índice único parcial de un token vivo por usuario `[PROPIO]` (refuerza «emitir
uno nuevo revoca el anterior»).

### 5.3 Contratos

| Ruta | Permiso / límite | Petición | Respuesta / errores |
|---|---|---|---|
| `POST /api/v1/admin/users/{id}/credential-reset` `[ADR §3]` | `users.manage` + reauth reciente; Admin objetivo sólo por Owner; nunca Owner ni uno mismo; objetivo `active` | `{ client_base_url }` | `201 { link: "<base>/reset#<código>", code, expires_at, link_uses_public_url }` una sola vez. `link_uses_public_url` se añadió el 2026-11-08, como en las invitaciones, para que la app elija la nota de dirección; `REAUTH_REQUIRED`; B3; `503` (expansiva) |
| `POST /api/v1/auth/credential-reset/redeem` `[ADR §3]` | público. **5/min IP para toda petición, y además** 5/h IP para los intentos con código no canjeable (exentos sólo los canjeables). Cada intento con código canjeable reserva un fallo **antes** de Argon2, así que un código no paga más hashes que el tope ni siquiera en paralelo. Es la misma forma que `register` tras la auditoría M1 de M24a-3 (D-338), aplicada aquí por el orquestador en 2026-11-08 antes de escribir código | `{ code, new_password }` | `204`; **cualquier** fallo, también de política, es el genérico `RESET_INVALID` sin Argon2 (ADR §3, fase 1). El cliente valida la longitud en local para que el usuario no vaya a ciegas |
| `GET /reset` | público, 30/min IP | — | HTML con un `<script>` fijado por hash |

- **Canje:** fase 1 fuera de transacción (token por hash canjeable + política; si falla, genérico sin Argon2; luego
  Argon2); fase 2 con `FOR UPDATE` objetivo y emisor por `id` → token → contador el último; reevalúa `canActOn` con
  roles y estados actuales, emisor conserva `users.manage`, ambos `active`, objetivo no Owner; consume; guarda hash;
  revoca **todas** las sesiones (y `session.revoked`); auditoría `users.credential_reset.redeemed`; diario
  `credential_changed {"via":"admin_reset"}` (restrictiva). **No** crea sesión.
- **Emisión:** auditoría `users.credential_reset.issued`; revoca el token vivo anterior.
  **Tal como se implementó (S1b, 2026-11-08):**
  - el objetivo desactivado da `409 users.target_disabled`, como `admin_user_status`; los demás motivos dan `403`
    con su `code`;
  - una base no válida da `400 credential_reset.base_url_invalid`;
  - la caducidad se configura con `MELORA_CREDENTIAL_RESET_TTL_HOURS` (por defecto 24, entre 1 y 720);
  - la emisión no escribe en el diario, solo hace el preflight (como `invitation_create`).
- **Página:** CSP `script-src 'sha256-…'` y nada más; el script lee `location.hash`, normaliza, lo pinta con
  `textContent` si es válido, `history.replaceState(null,'','/reset')`, sin red; `<noscript>` con los pasos y «el código
  es lo que va detrás de `#`» `[OWNER D-333]`.
- **Texto de las maquetas que se corrige:** D06 pinta `…/reset/R3TV-…` y «Creating this link signs luis out…»; la UI
  usa `…/reset#<26>` y dice que las sesiones se cierran **al usarlo** (D-331.1). El texto de 06 ya lo dice bien.

### 5.4 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1a** | server | 0063 + `TRUNCATE` de `test_owner_bootstrap.py` + GRANTs | M24a-3 |
| **S1b** | server | Emisión: servicio, ruta y pruebas unitarias. La base del enlace sale de `link_base.py` | S1a |
| **S2** | server | Canje en dos fases (A3, N5). Revoca las sesiones con el **mismo** mecanismo que `disable`, para que los streams de `/events` se cierren | S1b |
| **S3** | server | Defensas del canje, con la forma de `register`: 5/min por IP para toda petición, 5/h para códigos no canjeables, reserva antes de Argon2 y autorrevocación al tope (N2, B7). Lista exacta de rutas públicas | S2 |
| **S4** | server | Página `/reset` con CSP por hash y sus pruebas (hash fijado, un único script). `/reset/*` → 404 redactado. **Redacción en los logs:** una rama `reset[/;]` con el mismo tratamiento que `_is_invite_path` (decodificar 5 veces, minúsculas) y las tres variantes probadas | S1a |
| **S5** | server | Revocación de resets en `disable`/`role` (A3) + purga ampliada (`worker/invitation_purge.py`) | S2, M24a-2 |
| **I1** | test-verifier | A3: Listener ascendido tras emitir; emisor degradado, desactivado o sin `users.manage`; objetivo desactivado → canje genérico. Que las sesiones y los streams del objetivo caigan | S2, S5 |
| **I2** | test-verifier | Canje concurrente (dos canjes, uno gana) y N2/B7, incluida una ráfaga con un código canjeable | S3 |
| **C1a** | client | Hoja de reautenticación reutilizable (D-339), que sale solo ante `REAUTH_REQUIRED` | S1b |
| **C1b** | client | Diálogo «Reset password» con el enlace una sola vez (06 / D06). Reutiliza el par Copy/Share de 02b (`linkSharerProvider`) | C1a |
| **C2** | client | Pantalla de canje en la app («Reset password» antes del login). Acepta el código o el enlace entero (lo que va tras el último `#`). Valida la longitud en local. Al terminar va al login con un aviso propio (patrón `noticeMessage` del arreglo D de M24a-3) | S3 |

**Lecciones de M24a-3 que se trasladan, como hechos de cada encargo:**
- Toda clave que el cliente exija en una respuesta tiene que mandarla siempre el servidor (E1). Las pruebas usan
  la forma exacta que emite el servidor.
- Un cambio de acceso invalida todo lo que muestra la ficha (E2): la ficha refresca también lo que dependa del reset.
- En el emulador, la variable `MELORA_PUBLIC_URL=127.0.0.1` del owner hace que el enlace no valga desde el móvil:
  hay que escribir el de `10.0.2.2`.

### 5.5 Criterios de aceptación (emulador)

1. Owner emite reset a un Listener: enlace `…/reset#…` una vez, «expires in 24 hours».
2. Abrirlo en el navegador: el código se ve y la barra queda en `/reset`.
3. En la app del Listener, «Reset password» con el enlace entero o el código, contraseña nueva → vuelve al login; sus
   otras sesiones caen al momento; entra con la nueva.
4. El mismo enlace otra vez: error genérico. Emitir dos seguidos: sólo vale el último.
5. Como Admin, «Reset password» de otro Admin o del Owner aparece deshabilitado con motivo.

### 5.6 Pruebas obligatorias

**A3** (los tres casos del ADR) y N5 (emisor pierde `users.manage`). N2: fallo de política no calcula Argon2 y responde
el genérico; tope 10. Página: hash fijado (cambiar el script sin la CSP pone la prueba en rojo, pegar salida), un único
`<script>`, `/reset/X` → 404 y redactado. Conjunto exacto de rutas públicas = las cinco del ADR. Reset sobre Owner y
sobre uno mismo, denegados con su `code`.

### 5.7 Marcos

`06`, `D06`; acceso desde `05` / `D05`.

---

## 6. M24a-5 · Borrar usuario

### 6.1 Alcance

**Entra:** `delete_user_account(...)` `SECURITY DEFINER` (ADR §1 completo: `search_path = pg_catalog, pg_temp`,
`public.` calificado, A2 por `xmin` con y sin savepoint, N1 lista de permitidos para `system`, digest leído de
`app_user`, tombstone que falla si existe); `REVOKE TEMPORARY … FROM PUBLIC` salvo que una pieza demuestre un uso
legítimo; GRANTs `DELETE` de las seis tablas; `identity/user_deletion.py` sirve a CLI y API con el mismo código; la CLI
pasa a usar la función con actor `system` como `melora_owner`; diario `user_deleted`; `DELETE
/api/v1/admin/users/{id}`; el diálogo 07 / D07.

**No entra:** borrar la propia cuenta (D-328.7); reconciliación de tombstones tras restaurar (M25).

### 6.2 Migraciones

**`0064_delete_user_account`** (función, `REVOKE ALL … FROM PUBLIC`, `GRANT EXECUTE` sólo a `melora_app`; el worker no;
`REVOKE TEMPORARY`). **`0065_user_delete_grants`** (`DELETE` de `melora_app` en `job_requester`,
`user_scheduler_state`, `listen`, `playlist`, `personalization_settings`, `recommendation_item`). Las dos con batería
completa.

### 6.3 Contrato

`DELETE /api/v1/admin/users/{id}` — `users.delete` + reauth reciente; `canActOn` (nunca uno mismo ni el Owner; Admin no
sobre Admin). `204`; `REAUTH_REQUIRED`; B3; `409 LAST_OWNER`; `503 JOURNAL_UNAVAILABLE` (el borrado **no empieza** con
el diario caído, B1). Orden: `users.delete` con `record` estricto y actor real → estado privado por
`USER_SCOPED_TABLES` → función → `session.revoked` / cierre de streams → commit → `flush`. 07 / D07 enumera lo que se
borra y lo que se conserva (D-328.2).

### 6.4 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1** | server | 0064: la función y sus pruebas unitarias en base | 1a (digest, diario) |
| **S2** | server | 0065 + `user_deletion.py` sobre la función (CLI y API) + diario `user_deleted` | S1 |
| **S3** | server | `DELETE /admin/users/{id}` | S2, M24a-2 |
| **S4** | server | Ataques en `scripts/attack_audit_triggers.py` (I1 por la función; tabla temporal sombra) | S1 |
| **I1** | test-verifier | A2 con y sin savepoint, otra transacción, otro objetivo; N1 desde `melora_app`, `melora_owner` y un rol de prueba con `EXECUTE` | S2 |
| **I2** | test-verifier | Extremo a extremo por API y CLI; `melora_app` tiene `DELETE` en **cada** tabla de `USER_SCOPED_TABLES`; estado privado restante → falla sin seudonimizar | S3 |
| **C1** | client | Diálogo / hoja de borrar (07 / D07) y salida de la ficha | S3 |

### 6.5 Criterios de aceptación (emulador)

1. Owner borra un Listener desde «…» → confirmación 07 / D07 → desaparece de la lista; sus sesiones caen al momento.
2. Sus playlists, likes e historial ya no existen; las pistas descargadas siguen en la pool.
3. La auditoría muestra el borrado con el seudónimo, no con el nombre.
4. Como Admin, «Delete user» del Owner o de otro Admin está deshabilitado con motivo.

### 6.6 Pruebas obligatorias

Todas las de ADR §1 «Pruebas que lo sostienen», en particular: **A1** (tabla temporal sombra; en rojo con
`search_path = pg_catalog, public`, pegar salida); **A2** (sin entrada, otra transacción, otro objetivo → falla; dentro
de savepoint → funciona); **N1**; ataque I1 en rojo al quitar el paso 7; único Owner, sin digest y tombstone existente
→ fallan; `INSERT INTO user_tombstone` y `UPDATE` de seudonimización directos siguen denegados;
`test_the_application_role_cannot_pseudonymize_at_all` verde.

### 6.7 Marcos

`07`, `D07`.

---

## 7. M24a-6 · Traspaso de Owner

### 7.1 Alcance y contrato

`POST /api/v1/admin/users/{id}/owner-transfer` `[PROPIO la ruta]` con `{ current_password }`. Sólo el Owner; destino
Admin, `active` y distinto del actor. Contraseña verificada **fuera** de la transacción (N5) y sella `reauth_at`.
Transacción en el orden de ADR §8: `FOR UPDATE` de las dos filas por `id` → degradar al saliente → promover al destino
(en ese orden por el índice incondicional de `0003`) → `permissions_version` de ambos → revocar sesiones del **nuevo**
Owner → revocar resets pendientes e invitaciones de Admin del saliente (A3, A4) → `owner.transfer` en auditoría →
`owner_transferred {"to_digest"}` en el diario, contador el último → `pg_notify`. Clase expansiva (`503`).

Errores: `403 INVALID_CURRENT_PASSWORD`, `403 NOT_OWNER`, `409 TARGET_NOT_ACTIVE_ADMIN`, `TARGET_IS_SELF`, `503`.

**Contrato concreto (fijado por el orquestador el 2026-11-09, antes de S1b y C1):**

| Caso | Respuesta | `code` |
|---|---|---|
| Éxito | `204`, `Cache-Control: no-store` | — |
| Contraseña errónea; la sesión **no** se cierra, como en `/auth/reauth` (S0 de M24a-4) | `403` | `auth.invalid_current_password` |
| El actor no es el Owner | `403` | `auth.permission_denied` |
| El destino no existe | `404` | `users.not_found` |
| El destino no es un Admin activo | `409` | `users.target_not_active_admin` |
| El destino es uno mismo | `409` | `users.target_is_self` |
| El diario no está disponible | `503` con `Retry-After` | `journal.unavailable` |
| Demasiados intentos de contraseña (limitador compartido con `/auth/reauth`, añadido en la revisión de C1) | `429` con `Retry-After` | `rate_limited` |
| Cuerpo inválido | `422` | el de siempre |

El cliente del Owner saliente no espera nada del cuerpo de la respuesta: su rol nuevo le llega por el evento de cuenta
y por la recarga de `bootstrap`. El nuevo Owner pierde sus sesiones y tiene que volver a iniciar sesión.

**No entra:** traspaso a un Listener (hay que ascenderlo antes); deshacer el traspaso por la API.

### 7.2 Piezas

| Pieza | Quién | Contenido | Depende de |
|---|---|---|---|
| **S1** | server | Ruta y transacción, con A3/A4 | M24a-2, -3, -4 |
| **I1** | test-verifier | Orden degradar-promover (promover primero viola el índice: mutación), revocaciones, concurrencia con un cambio de rol | S1 |
| **C1** | client | Diálogo «Make owner» con contraseña (08 / D08) y refresco del propio rol | S1 |

### 7.3 Criterios de aceptación (emulador)

1. El Owner abre la ficha de un Admin → «Make owner» → contraseña → «Transferring…» → su menú pasa a Admin al momento.
2. El nuevo Owner tiene que volver a iniciar sesión y entonces ve las acciones de Owner.
3. Los resets que emitió el saliente sobre Admins dejan de valer.

### 7.4 Pruebas obligatorias

Contraseña errónea no cambia nada; destino Listener, desactivado o uno mismo → `code`; dos traspasos concurrentes →
uno gana; nunca hay dos Owners ni cero; diario con el sujeto del saliente y `to_digest` del entrante.

### 7.5 Marcos

`08`, `D08`.

---

## 8. Dependencias entre entregas

| Entrega | Necesita | Motivo |
|---|---|---|
| 1a | — | cimientos |
| 1b | 1a | patrón de contraseña actual como reauth (`/me/password`) y `reauth_at` |
| 2 | 1a | diario (`user_disabled`, `role_changed`, …) y digest como sujeto |
| 2 (B4) | 1a | cierra también los streams de las revocaciones de `/me/password`; hasta 2, caen por el mecanismo actual |
| 3 | 1a, 2 | digest al crear (H1), diario para la clase expansiva; A4 se engancha a `disable`/`role` de 2 |
| 4 | 1a, 2, 3 | módulos de código y de `client_base_url` (3 S1/S2), página gemela (3 S7); A3 se engancha a 2 |
| 5 | 1a, 2 | la función lee el digest (1a); `user_deleted` en el diario; ficha y eventos (2). Independiente de 3 y 4 salvo que sus tablas cascaden con la FK (lo comprueba I2) |
| 6 | 2, 3, 4 | revoca invitaciones (3) y resets (4) del saliente |

Orden recomendado: 1a → 1b → 2 → 3 → 4 → 5 → 6. Cliente y servidor de una misma entrega pueden solaparse
(`model-policy.md` §7); dos agentes del mismo lado, no.

## 9. Suposiciones para el owner

1. **[SUPOSICIÓN] Partir M24a-1 en 1a (cimientos + cambiar contraseña) y 1b (email, nombre, avatar, 2FA)**, con el
   digest adelantado a 1a (§0.1).
2. **[SUPOSICIÓN] Entre 1a y 2 los otros dispositivos caen en su siguiente petición o a los 30 s**, no al momento; el
   aviso inmediato llega con M24a-2.
3. **[SUPOSICIÓN] Editar perfil (nombre y avatar) no tiene marco.** Se propone una pantalla con el estilo de 09 / D09
   desde «Edit», con «Change photo», «Remove photo» y el campo de nombre. ¿Basta o quiere maqueta antes de 1b?
4. **[SUPOSICIÓN] Quitar el avatar** (`DELETE /me/avatar`) no está en la maqueta; se propone ofrecerlo.
5. **[RESUELTA] Privacidad y borrar historial.** La corrección de D-327 deja fuera de M24a borrar el historial y su
   retención, porque siguen en pie D-169 y D-171. Las filas «Private session» y «Use my history» de 09 sólo muestran y
   conectan lo que ya existe.
6. **[SUPOSICIÓN] Caducidades ofrecidas al invitar:** 1, 7 y 30 días, 7 por defecto (02 / D02 pintan «Link expires
   after»; `[A VERIFICAR]` las opciones exactas del marco, que mandan).
7. **[SUPOSICIÓN] Hasta su entrega, «Reset password», «Delete user» y «Make owner»** se ven deshabilitados con «Not
   available yet» en la ficha de M24a-2 (alternativa: ocultarlos).
8. **[SUPOSICIÓN] Aceptar invitación en escritorio** usa el flujo de 04 en el shell de escritorio (no hay `D04`).
9. **[SUPOSICIÓN] Números:** nombre visible ≤ 64; avatar ≤ 40 MP en cabecera; vaciado periódico del diario cada 60 s.
10. **[SUPOSICIÓN] Crear una invitación responde `503` con el diario caído**, como el registro. ADR §6 no la lista entre
    las expansivas; la alternativa es dejarla crear y que falle sólo el registro.
11. **[SUPOSICIÓN] La CLI `delete-user` sigue sin escribir `user_deleted` hasta M24a-5** (hoy tampoco hay diario de
    borrados): un borrado por consola entre 1a y 5 no sobrevive a una restauración, igual que hoy.

## 10. Riesgos

- **1a es la entrega más delicada y la menos visible:** el formato del diario es append-only y no se puede corregir
  después (D-105). La revisión y la auditoría de 1a tienen que centrarse en el formato, B2 y el digest.
- **El digest de 1a tiene que ser bit a bit el que hoy escribe `user_deletion.py`:** si difiere, los tombstones previos
  y la reconciliación de M25 no casan. Prueba obligatoria en 1a.
- **Renumeración respecto de ADR §10** (§0.2): cualquier agente que lea el ADR verá otros números; el encargo tiene que
  citar esta spec.
- **`403` y no `401` para la contraseña actual errónea** (§0.3): si el cliente ya decide la salida por estado `401`, un
  `401` aquí echaría al usuario al fallar la contraseña.
- **Ampliar `/me/bootstrap`** con campos nuevos en 1b y 2 (§0.3, discriminadores).
- **`REVOKE TEMPORARY … FROM PUBLIC`** en M24a-5 puede romper algo que hoy use tablas temporales (librerías, pruebas);
  la pieza tiene que buscarlo antes.
- **Volumen:** siete aprobaciones, cada una con revisión, auditoría, batería completa y emulador.
