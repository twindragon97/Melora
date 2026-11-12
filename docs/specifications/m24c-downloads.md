# M24c · Administración de descargas — especificación

Fecha: 2026-11-09. Estado: **borrador para el orquestador**; las decisiones abiertas del §10 las decide el owner.

Fuentes que **no** se reabren: D-343 y D-344 (`docs/discovery/open-questions.md`), las maquetas aprobadas
`docs/design/m24c-mobile.html` (marcos 01-09) y `docs/design/m24c-desktop.html` (D01-D09), que son la fuente 1:1;
el descubrimiento `docs/discovery/m24c-discovery.md` (§2 hechos, §3 troceado de partida); ADR-0005, ADR-0027
(canal de tiempo real), ADR-0028 (planificador) y ADR-0039 (administración de usuarios, M24a).

Etiquetas: **[D-nnn]** decidido por el owner · **[ADR]** fijado en un ADR · **[PROPIO]** propuesta de esta spec,
revisable · **[A VERIFICAR]** dato que la pieza de implementación comprueba en el código antes de escribir, y que
si resulta distinto gana el código y se anota aquí.

---

## 0. Resumen y troceado

M24c da al Admin/Owner la cola global de descargas: verla (cifras, cuentas, detalle de una cuenta, estado del
freno), pausarla para todos, fijar la concurrencia (1-4), reintentar en bloque lo fallido y adelantar una descarga
(«Download next»). Todo en tiempo real desde el principio (D-343 P11). Antes del reintento masivo se cierra el defecto
de `docs/improvements.md` §28.13 (aquí «§13»): el «Try again» de un usuario reencola el job de todos.

### 0.1 Entregas

| Entrega | Contenido | Migración | Piezas | Marcos |
|---|---|---|---|---|
| **M24c-1** | **Vista de la cola, sólo lectura, + tiempo real admin.** `GET /admin/downloads/queue`: cifras Downloading/Queued/Failed, «N can be retried», «Jobs by account», estado de pausa (quién y cuándo), freno, `max_parallel_jobs`. Evento SSE `admin.downloads_queue.changed`. Trigger `melora_scheduler`. El cliente deja el mock entero; los controles se pintan pero quedan **inertes y deshabilitados** hasta su entrega | **0066** trigger de aviso en `acquisition_scheduler` | S1 servidor (GET + proyección), S2 tiempo real (hub admin + canal), I1, C1 (móvil+escritorio, sólo lectura) | 01, 02, 08 / D01, D02, D08 |
| **M24c-2** | **Pausa global.** `PUT`/`DELETE /admin/downloads/queue/pause`, confirmación al pausar, «paused by {admin} at {hora}», aviso a los hubs de usuario para que el Listener vea «Downloads are paused by the administrator» en vivo | **0067**: `admin_paused_by` + `GRANT UPDATE (admin_paused_at, admin_paused_by)`, **y además** lo que era 0068 (recorte >4, `CHECK 1..4`, `GRANT UPDATE (max_parallel_jobs)`). Fusión del orquestador (D-345): las dos tocan los privilegios de `acquisition_scheduler`, ya están decididas y así se ahorra una batería completa | S3, I2, C2 | 03, 04, 09 / D03, D04, D09 |
| **M24c-3** | **Concurrencia.** `PUT /admin/downloads/settings/max-parallel-jobs` (1-4), hoja/diálogo con aviso | — (su migración va en 0067) | S4, I3, C3 | 06 / D06 |
| **M24c-4** | **Detalle de una cuenta** (sólo lectura). `GET /admin/downloads/queue/accounts/{user_id}`, registro de interés por sesión, eventos `admin.downloads_account.changed` y `admin.download.progress` | — | S5, I4, C4 | 05 (sin botones) / D05 (sin botones) |
| **M24c-5** | **§13: el «Try again» de un usuario deja de tocar a los demás** (enmienda de ADR-0005 §8). Sin pantalla nueva | — | S6, I5 | — |
| **M24c-6** | **Reintento masivo** de fallidos reintentables | — `[A VERIFICAR]` | S7, I6, C5 | 07, 08 / D07, D08 |
| **M24c-7** | **Prioridad:** «Download next» / «Remove priority» sobre `admin_priority` | **0068** (antes 0069) `GRANT UPDATE (admin_priority)` a `melora_app` | S8, I7, C6 | 05 / D05 |

**Ajustes del orquestador (D-345):**
- **M24c-1 se parte en dos tramos**, los dos dentro de su APROBADO:
  - **1a:** `GET` y pantalla de solo lectura, con relectura cada 30 s.
  - **1b:** trigger 0066, hub admin y eventos.

  Cumple «tiempo real ya» sin una primera entrega de seis piezas.
- **La migración que era 0069 pasa a llamarse 0068**, porque 0068 queda libre con la fusión.
- **La entrada «All users · N jobs» del perfil** usa `GET /admin/downloads/queue?register=false`, que no registra
  interés en los eventos de admin. Así abrir el perfil no da 90 s de suscripción.

Orden: 1 → 2 → 3 → 4 → 5 → 6 → 7. **5 antes de 6 es obligatorio** (D-343 P5). 4 antes de 7 porque «Download next»
vive en el detalle. Cada entrega se cierra con su revisión y auditoría antes de su paquete de prueba
(`milestone-gates.md`); se puede pedir el APROBADO por entrega o agrupar 1-3 y 4-7 (decisión del orquestador).

**Reparto por pieza** (`agent-boundaries.md`): `S` = `server-engineer`, implementación **y** pruebas unitarias;
`I` = `test-verifier`, pruebas de integración después, con el código puesto; `C` = `flutter-client-engineer`. Una
pieza por encargo. S2 (tiempo real) va separada de S1 a propósito: es la de más riesgo y la que más se come las
pruebas.

### 0.2 Lo que cambia respecto al descubrimiento §3

- **La vista va primero y con el tiempo real**, no la pausa: una pantalla con interruptor real y cifras de mentira es
  una prueba de emulador confusa. M24c-1 retira el mock de una vez.
- **El freno no es entrega aparte** (era M24c-6): con D-343 P7 = sólo el estado actual, son tres campos del `GET`.
- **La pausa necesita migración**, cosa que el descubrimiento no decía: 0035 da a `melora_app` **sólo `SELECT`**
  sobre `acquisition_scheduler` (`0035_download_scheduler_schema.py:322`), igual que para `max_parallel_jobs`.
- **§13 es entrega propia** (M24c-5), antes del reintento masivo.

### 0.3 Convenciones comunes

- **Rutas** bajo `/api/v1/admin/downloads/…` `[PROPIO]`. Respuestas JSON con `Cache-Control: no-store` **en todas**,
  también en los errores (llevan nombres de cuentas y actividad).
- **Errores** en el envoltorio existente, `code` en minúsculas con punto (M24a §0.3). Comunes a todas:
  `401` (sin sesión, como el resto), `403 auth.permission_denied` (comprobado en S1: es el `code` de la dependencia de
  permisos y de las rutas admin de M24a), `503 unavailable` (base no disponible o `lock_timeout`, patrón de `admin_settings.py:60-62`), `422
  validation_error` para cuerpos mal formados.
- **Permisos** [D-343 P4, ADR-0005 §12]: lectura `downloads.queue.read`; pausa, prioridad y reintento
  `downloads.queue.manage`; concurrencia `downloads.settings.manage`. Admin y Owner por paquete, nada retirable. El
  cliente decide qué controles pinta **por `permissions[]`**, no por el rol: un control sin su permiso se oculta
  `[PROPIO]` `[A VERIFICAR que /me/bootstrap ya lleva permissions[] con estos tres valores]`.
- **Sin reautenticación** en ninguna ruta (D-343 P10; ADR-0006 §8 no las lista).
- **Auditoría** en modo estricto (`record`, `audit/store.py`), en la misma transacción que el cambio: si no se puede
  escribir, el cambio no ocurre y se responde `503`. **Nunca** lleva identidad de solicitantes (D-343 P10, D-45,
  D-85): ni `target_user`, ni lista de usuarios; números sí. `audit_event.action` **no tiene `CHECK`** en base
  (comprobado: 0007 sólo restringe `outcome`, `actor_kind`, roles e identidades), así que las acciones nuevas no
  piden migración; sí entran en `AuditAction` (`audit/entry.py:66`) y en la tupla literal que vigile la prueba de
  arquitectura `[A VERIFICAR su nombre]`. Las llamadas idempotentes que no cambian nada **no** se auditan.
- **Etiquetas del registro de auditoría en el cliente** (pantalla de M24a): cada acción nueva necesita su texto en
  la pieza C de su entrega `[A VERIFICAR cómo pinta hoy una acción desconocida]`.
- **Migraciones:** la primera libre es **0066** (la última es `0065_user_delete_grants.py`). Una pieza con migración
  ejecuta la **batería de integración completa** (`.claude/rules/server.md`); todo comando fuera de pytest con
  `MELORA_DB_NAME=melora_ci`.
- **UI:** `docs/architecture/ui-feedback-guide.md` §3 en toda pieza C. Fidelidad 1:1 con el HTML del marco.
- **Imagen Docker:** cada entrega con cambio de servidor reconstruye `api` **y** `worker` antes de la prueba del
  emulador.

### 0.4 Definiciones que fijan las maquetas

Estados de `acquisition_job` (ADR-0005 §2). La implementación actual **nunca escribe** el estado `paused` del job
(la pausa global es derivada, ADR-0005 §6; la propia vive en `job_requester`), y los jobs nacen en `queued`
(`service.py:669-672`).

| Término de la UI | Definición `[PROPIO salvo cita]` |
|---|---|
| **Solicitante vivo** | `job_requester.state IN ('active','paused')` (`LIVE_REQUESTER_STATES`, `models.py:127`) |
| **Downloading** (cifra) | nº de jobs **distintos** con `state IN ('downloading','validating')` |
| **Queued** (cifra) | nº de jobs distintos con `state IN ('requested','resolving','queued','paused')` **y** al menos un solicitante vivo. `awaiting_pick` **no** cuenta: está aparcado esperando al usuario (D-33), no en la cola |
| **Failed** (cifra) | nº de jobs distintos con `state = 'failed'` **y** al menos un solicitante no `cancelled`. Un `failed` sin nadie detrás no se va a reintentar ni lo ve nadie. D-58 acota la ventana sola: pasados 30 días la atribución se purga y el job sale de la cifra |
| **N can be retried** | los de «Failed» con `failure_class ∈ RETRYABLE_FAILURES` (`transient`, `unavailable`, `rate_limited`; `models.py:172`). Fuera: `upstream_changed`, `not_found`, `forbidden`, `validation`, `poison`. «{Failed − N} more failed for good» del marco 07 es la diferencia |
| **Job compartido** | cuenta **una vez** en las cifras y aparece bajo **cada** cuenta que lo pide. El detalle de una cuenta no dice si otra lo pide [D-343 P1]. **Efecto aceptado** (auditoría de M24c-1a, I-1): restando `sum(jobs por cuenta) − (downloading + queued)` se deduce que hay jobs compartidos, y con dos cuentas cuántos. No dice qué pistas, y es menos de lo que ya enseña el detalle por cuenta de M24c-4 |
| **N jobs** de una cuenta | jobs vivos (Downloading ∪ Queued) con un solicitante vivo de esa cuenta |
| **Etiqueta `active` / `queued`** | `active` si alguno de esos jobs está en Downloading; si no, `queued` |
| **Orden de «Jobs by account»** | `active` primero, luego nº de jobs desc., luego nombre visible `[PROPIO]` |

---

## 1. M24c-1 · Vista de la cola y tiempo real admin

### 1.1 Alcance

Marcos 01, 02, 08 y D01, D02, D08. La entrada del perfil (móvil, «Server download queue · All users · N job(s)») y
la de la barra lateral de escritorio («Download queue», entre «Users and access» y «Audit log», D-344) leen el mismo
`GET`. El interruptor, «Maximum parallel jobs» y «Retry failed jobs» se pintan con su valor real pero
**deshabilitados** hasta M24c-2/3/6 `[PROPIO]`; las filas de cuenta muestran el chevron pero no navegan hasta
M24c-4. Si el owner prefiere ocultarlos, es un cambio de C1 sin efecto en el servidor.

### 1.2 Migración 0066 · aviso del planificador

```sql
CREATE FUNCTION public.melora_scheduler_notify() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  PERFORM pg_catalog.pg_notify('melora_scheduler', '');
  RETURN NULL;
END $$;
-- Sin ALTER ... OWNER: el dueño es el rol que aplica las migraciones (env.py), como en todas las anteriores;
-- el nombre del rol es configurable y no se fija a mano (auditoría de S2a, H2).
REVOKE ALL ON FUNCTION public.melora_scheduler_notify() FROM PUBLIC;

CREATE TRIGGER tr_acquisition_scheduler_notify
AFTER UPDATE ON public.acquisition_scheduler
FOR EACH ROW WHEN (
     OLD.admin_paused_at   IS DISTINCT FROM NEW.admin_paused_at
  OR OLD.max_parallel_jobs IS DISTINCT FROM NEW.max_parallel_jobs
  OR OLD.brake_level       IS DISTINCT FROM NEW.brake_level
  OR OLD.brake_until       IS DISTINCT FROM NEW.brake_until
  OR OLD.brake_reason      IS DISTINCT FROM NEW.brake_reason)
EXECUTE FUNCTION public.melora_scheduler_notify();
```

- **Por qué un trigger y no avisar desde la API:** el freno lo escribe la función de reclamación del worker
  (0036/0037, `SECURITY DEFINER`); la API no se entera. Un único mecanismo cubre a los dos escritores.
- **Sin carga útil**, como `melora_downloads` (enmienda de ADR-0027 del 2026-10-21): `LISTEN` no tiene control de
  privilegios y el aviso no debe decir nada; sólo dispara una relectura.
- **El `WHEN` excluye** `next_start_not_before` y los contadores del freno que la reclamación escribe en cada vuelta:
  sin él, cada reclamación avisaría.
- No es `SECURITY DEFINER`: `pg_notify` no pide privilegios. El dueño de la función es el rol que aplica las
  migraciones, y que el `UPDATE` hecho dentro de las funciones definer de 0037 dispare el trigger lo comprueba la
  integración de S2a.
- **Para S2b** (auditoría de S2a, H1 y H3):
  - `HubRegistry.refresh()` descarta la relectura si la `version` no sube (`hub.py:~369`). Un cambio de pausa o de
    freno no sube la versión del usuario, así que el criterio de envío tiene que ser «cambió el contenido» (por
    ejemplo `queue_wait`), no «subió la versión».
  - El aviso `melora_scheduler` necesita su propio agrupador con un intervalo mínimo (1 s) en vez de marcar sucios
    todos los hubs en cada aviso.

### 1.3 Contrato · `GET /api/v1/admin/downloads/queue`

Permiso `downloads.queue.read`. **Efecto lateral:** registra el interés de la sesión en la cola (§1.5).

`200`, `Cache-Control: no-store`:

```json
{
  "stats": { "downloading": 2, "queued": 4, "failed": 9, "retryable_failed": 7 },
  "accounts": [
    { "user_id": "…", "display_name": "joel", "username": "joel", "avatar_version": "…", "jobs": 3, "tag": "active" }
  ],
  "pause": { "paused": false, "paused_at": null, "paused_by": null },
  "brake": { "state": "none", "reason": null, "until": null },
  "max_parallel_jobs": 2,
  "max_parallel_jobs_limit": 4,
  "generated_at": "2026-11-09T13:20:00.123456+00:00"
}
```

- `accounts[]`: sólo cuentas con algún job vivo; vacío ⇒ el cliente pinta el estado vacío (08). Los campos de
  identidad son los de la lista de usuarios de M24a `[A VERIFICAR nombres; el avatar/iniciales sale igual que allí]`.
- `pause.paused_by` (desde M24c-2): `{ "user_id", "display_name" }` o `{ "deleted": true }` si la cuenta se borró
  (§10, Q1). En M24c-1 la columna aún no existe: `paused_by` va `null`.
- `brake.state` [D-343 P3, P7], calculado como lo calcula la reclamación, **incluido el olvido perezoso**
  (`0037:150-157`): si `brake_level > 0` y `now() − greatest(brake_until, last_signal_at) ≥ brake_decay_s`, el freno
  ya no existe aunque la fila no se haya actualizado.

| `brake.state` | Condición | Texto (marco 02) |
|---|---|---|
| `none` | `brake_level = 0` o ya olvidado | (sin línea) |
| `active` | `brake_until > now()` | «Slowed down until {until} — {motivo}» · «The server did this on its own and will resume by itself.» |
| `recovering` | `brake_level > 0`, `brake_until ≤ now()`, sin olvidar | «Downloading one at a time for a while — {motivo}» `[PROPIO, el marco no lo dibuja]` |

| `brake.reason` (`0035`, `CHECK`) | {motivo} |
|---|---|
| `rate_limited` | «YouTube rate limit» (marco 02) |
| `bot_check` | «YouTube bot check» `[PROPIO]` |
| `unavailable_streak` | «Several tracks in a row were unavailable» `[PROPIO]` |

`{until}` va en UTC; el cliente lo pinta en hora local. El motivo es visible **sólo** aquí: el Listener sigue sin
verlo (ADR-0028 §1, `slowed_down`).

**Transacción:** una sola, `REPEATABLE READ, READ ONLY`, para que las cuatro cifras y las cuentas cuadren entre sí.
Sin bloqueos. La consulta agrega en SQL; nunca devuelve filas de job.

### 1.4 Tiempo real · evento `admin.downloads_queue.changed`

Borrador de la enmienda de ADR-0027 en el **Anexo A**. Resumen de lo que la pieza S2 implementa:

- **Por el mismo stream** `GET /api/v1/events`. Nombre nuevo ⇒ el cliente instalado lo descarta (aditivo, igual que
  `artwork.changed`).
- **Carga:** exactamente el cuerpo del `GET` de §1.3. Sin `version`: no es estado de descarga de un usuario y no
  entra en el suelo de ADR-0027 §4. El cliente aplica el último por `generated_at`.
- **A quién:** sólo a los streams cuya **sesión registró interés** (§1.5) y cuyo usuario es el de la anotación.
  Que el usuario **siga** teniendo `downloads.queue.read` lo garantiza el registro, no una comprobación en cada envío
  (§1.6.1): perder el permiso borra el interés. Nunca a nadie más, ni siquiera vacío.
- **Disparadores** (marcan sucio el *hub admin*, uno por proceso):
  1. un aviso de `melora_downloads` (cualquier cambio de descargas de cualquier usuario, ADR-0027 §2);
  2. un aviso de `melora_scheduler` (§1.2);
  3. el `COMMIT` de cualquier escritura admin de M24c en la propia API (pausa, concurrencia, prioridad, reintento),
     marcando sucio en proceso tras confirmar — vale porque la API es una réplica (ADR-0027 §10).
- **Ritmo:** el hub admin relee como mucho **una vez por segundo** `[PROPIO]` (el de usuario, 250 ms) y sólo envía
  si el cuerpo cambió respecto al último enviado.
- **Huecos aceptados** (Anexo A): un cambio de job cuyos únicos solicitantes están en pausa propia no sube ningún
  contador ni avisa (`melora_downloads` sólo avisa si el ayudante encontró fila, enmienda 2026-10-21). Lo recoge la
  relectura de respaldo del cliente (30 s con stream, ADR-0027 §7), que para esta pantalla es repetir el `GET`.

### 1.5 Registro de interés (patrón de M27)

- `GET /admin/downloads/queue` anota `(session_id → "queue")` en memoria con caducidad **90 s** `[PROPIO]`.
- El cliente, con la pantalla visible, repite el `GET` cada 30 s (es su relectura de respaldo): renueva el interés.
  Al salir de la pantalla deja de renovarlo y caduca solo. Un minuto y medio de envíos de más a un admin que ya se
  fue es el coste aceptado de no tener una llamada de baja.
- Se pierde al reiniciar la API; el cliente lo recupera con su siguiente `GET` (≤ 30 s) o al reabrir el stream,
  que en esta pantalla dispara un `GET` inmediato.
- **Por qué no `?include=admin_queue` en el stream:** cambiar de pantalla obligaría a reconectar, y la conexión nueva
  desplaza a la vieja (ADR-0027 §1, `superseded`).

### 1.6 Aislamiento (D-343 P11, auditoría de privacidad)

1. **Perder el permiso corta la entrega en el acto** (orquestador, 2026-11-09; ver §11, riesgo 2). Cualquier cambio de
   permisos emite `account.permissions_changed` y el hub ya lo recibe por usuario. Al recibirlo, el hub admin borra
   el interés de todas las sesiones de ese usuario. Para volver a recibir eventos hay que repetir el `GET`, que
   comprueba el permiso. No se comprueba el permiso en cada envío y no hay ventana de 30 s.
   Dos cierres de la auditoría de S2b-1 hacen que esto sea cierto (B1, B2):
   - **Relectura tras anotar:** el `GET` anota y vuelve a leer el permiso. Si ya no lo tiene, borra la anotación
     y responde `403`. Esto cubre la retirada que se confirma entre la primera lectura y la anotación.
   - **Vaciado en la reconexión:** `on_reconnect` del listener vacía el registro, porque los avisos perdidos
     mientras estaba caído no se pueden reconstruir. El cliente lo rehace con su `GET` (≤ 30 s).
   - `session.revoked` borra la anotación de esa sesión.
2. **Un usuario sin el permiso nunca entra en el registro:** el `GET` le responde `403` antes de anotar.
3. El evento **no** lleva detalle de jobs ni pistas: sólo cifras y cuentas (lo mismo que el `GET`).
4. Nada del aviso de `NOTIFY` llega al evento (ADR-0027 §2: sus datos nunca deciden nada).
5. **Ninguna** cifra global entra en los eventos de usuario ni en `GET /me/downloads` (ADR-0005 §3, L177).

### 1.7 Auditoría

Ninguna: es lectura. (El registro de M24a audita escrituras.)

### 1.8 Criterios de aceptación (emulador)

1. Owner abre la cola con dos cuentas descargando: cifras y filas coinciden con lo pedido; una pista pedida por las
   dos cuentas cuenta **una** vez en «Downloading» y aparece bajo las dos.
2. Con la pantalla abierta, el Listener pide otra pista: la cifra «Queued» y su fila cambian **sin tocar nada**,
   en ≤ 2 s.
3. Forzar el freno (sembrar `brake_until` en `melora` del owner **no**: en la base del emulador con el procedimiento
   de prueba) ⇒ aparece la nota ámbar de 02 con hora local y motivo; al vencer, desaparece o pasa a `recovering`.
4. Cola vacía ⇒ marco 08; «Retry failed jobs» con «No failed downloads» y deshabilitado.
5. Un Listener que llama al `GET` recibe `403`; con el stream abierto **no** recibe ningún
   `admin.downloads_queue.changed` mientras un admin mira la cola (comprobar en el log del cliente o con `curl -N`).
6. Escritorio: la entrada de la barra lateral lleva a D01 con su maquetación propia, no a la vista móvil.

### 1.9 Pruebas obligatorias (con mutación vista en rojo y revertida)

| Prueba | Mutación que debe ponerla en rojo |
|---|---|
| Job compartido cuenta 1 en `downloading` y aparece en 2 cuentas | Quitar la agrupación por job en las cifras, contando las filas de la unión con `job_requester`. En la consulta de cuentas, `count(DISTINCT)` y `count(*)` dan lo mismo por el índice `ux_job_requester_live` (una fila viva por job y usuario, 0016:279-285); el `DISTINCT` se mantiene por si ese índice cambia. (Corregido tras la revisión de S1 e I1.) |
| `awaiting_pick` no cuenta en `queued` | añadir `awaiting_pick` a la lista |
| `failed` con todos los solicitantes `cancelled` no cuenta | quitar el filtro de solicitante |
| `retryable_failed` excluye `poison` y `not_found` | usar «todas las clases» |
| `brake.state = none` cuando el olvido perezoso ya toca | quitar la condición de `brake_decay_s` |
| Listener ⇒ `403`, y no anota interés | anotar antes de comprobar permiso |
| Sesión con interés que pierde el permiso no recibe el siguiente evento | no borrar el interés con `account.permissions_changed` |
| Permiso retirado mientras el `GET` está en vuelo ⇒ no queda anotación | quitar la segunda lectura del permiso tras anotar |
| Reconexión del listener ⇒ el registro se vacía | no vaciarlo en `on_reconnect` |
| El trigger 0066 avisa al cambiar `admin_paused_at` y **no** al cambiar `next_start_not_before` | quitar el `WHEN` |
| `no-store` en `200` y en `403` | quitar la cabecera del error |
| Integración (I1): dos usuarios reales, job compartido, foto coherente bajo `REPEATABLE READ` | leer las cifras en dos transacciones |

---

## 2. M24c-2 · Pausa global

### 2.1 Alcance

Marcos 03, 04, 09 y D03, D04, D09. Pausar pide confirmación (D-343 P12, texto de 03 aprobado en D-344, con «Downloads
already running will finish»); **reanudar no pregunta** (D-344). La pausa es sólo `admin_paused_at` (ADR-0028 §1): no
toca la pausa propia ni el freno.

### 2.2 Migración 0067

```sql
ALTER TABLE public.acquisition_scheduler
  ADD COLUMN admin_paused_by uuid NULL,  -- SIN FK, ver abajo
  ADD CONSTRAINT ck_acquisition_scheduler_paused_by
      CHECK (admin_paused_by IS NULL OR admin_paused_at IS NOT NULL);
GRANT UPDATE (admin_paused_at, admin_paused_by) ON public.acquisition_scheduler TO melora_app;
```

- **Contradice la nota de ADR-0028 §2.1** «Sin datos de usuario (sólo ids de job)». Se enmienda (Anexo C): la columna
  es del **actor administrativo**, no de un solicitante, y no dice qué pidió nadie. El worker no lee la tabla
  directamente (sus funciones son definer y no devuelven esa columna). Comprobado el 2026-11-09: el único `GRANT` sobre
  la tabla es el `SELECT` a `melora_app` (0035:322).
- **Por qué columna y no leer la última entrada de auditoría:** la retención de auditoría la configura el admin y
  puede purgar la entrada mientras la cola sigue en pausa; el «paused by» desaparecería.
- **Sin FK (decisión del orquestador, 2026-11-09).** Con una FK hacia `app_user`, la regla de `server.md` obliga a
  meter `acquisition_scheduler` en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py`, y eso vaciaría la
  fila singleton de la que depende la reclamación. El choque es seguro, no un riesgo. El nombre se resuelve con
  `LEFT JOIN app_user`, y un uuid huérfano se pinta como cuenta borrada (§10, Q1).
- **Borrar la cuenta del admin que pausó**: la pausa **sigue**. Para no dejar el uuid del borrado en una tabla
  compartida, `delete_user_in_transaction` (`identity/user_deletion.py`) ejecuta
  `UPDATE acquisition_scheduler SET admin_paused_by = '00000000-0000-0000-0000-000000000000' WHERE admin_paused_by = :user_id`
  (**uuid nulo como marca de «cuenta borrada»**, decisión del orquestador del 2026-11-10 tras la revisión de S3b-1:
  con `NULL` el caso Q1 sería imposible de distinguir de una pausa sin autor; el uuid nulo no identifica a nadie y el
  `LEFT JOIN` ya lo pinta como `{"deleted": true}`) junto a
  `_delete_private_state`, antes de llamar a la función. Para eso basta el `GRANT` de esta misma 0067, y la función
  inmutable de 0064 no se toca, de modo que sus 23 pruebas y el script de ataques siguen valiendo. Redefinir
  `delete_user_account` queda descartado.
- **El borrado avisa por `melora_scheduler`**: el disparador de la 0066 no mira `admin_paused_by` (solo
  `admin_paused_at`, `max_parallel_jobs` y `brake_*`), así que si el `UPDATE` de arriba afectó a una fila,
  `delete_user_in_transaction` ejecuta `SELECT pg_notify('melora_scheduler', '')` en la misma transacción (payload
  vacío; entrega al commit). Con 0 filas no se notifica. (El texto de la 0067, «`admin_paused_by` cambia siempre a
  la vez que `admin_paused_at`», es inexacto por este camino; la migración está aplicada y no se edita.)
- La FK queda como alternativa descartada.

### 2.3 Contratos

**`PUT /api/v1/admin/downloads/queue/pause`** — `downloads.queue.manage`. Cuerpo vacío.
**`DELETE /api/v1/admin/downloads/queue/pause`** — `downloads.queue.manage`.

Las dos responden `200` con el objeto `pause` de §1.3 y `no-store`. **Idempotentes**: pausar lo pausado o reanudar lo
no pausado devuelve el estado actual, **no** reescribe quién ni cuándo y **no** audita (mismo criterio que el no-op de
la pausa propia, ADR-0028 §6). Errores: los comunes (§0.3).

### 2.4 Transacción

Pausar, en una transacción `READ COMMITTED` con `SET LOCAL lock_timeout = '5s'` `[PROPIO]`:

1. `UPDATE acquisition_scheduler SET admin_paused_at = now(), admin_paused_by = :actor WHERE id = 1 AND
   admin_paused_at IS NULL RETURNING …`.
2. 0 filas ⇒ ya estaba en pausa: `SELECT` del estado y `COMMIT` sin auditar.
3. 1 fila ⇒ auditoría estricta `downloads.queue.paused` y `COMMIT`.
4. Tras el `COMMIT`: el trigger de 0066 avisa por `melora_scheduler`.

Reanudar es simétrico (`SET admin_paused_at = NULL, admin_paused_by = NULL WHERE id = 1 AND admin_paused_at IS NOT
NULL`), con `downloads.queue.resumed`, **y despierta al worker** como hace «Resume all» con el drenador (ADR-0028 §1,
R-L5). **Verificado el 2026-11-10: el worker no tiene canal de despertar.** El `wake()` de ADR-0028 es del
drenador, que vive en la API. El worker vuelve a reclamar cada `job_poll_interval_seconds`, 5 s por defecto
(`acquisition/settings.py:92`). La centinela de pausa también acota su espera a ese sondeo (`worker.py`, `_run_once`).
Por eso, después de reanudar, la primera descarga arranca en **≤ 5 s**, sin canal nuevo. Un canal de despertar del
worker queda fuera de M24c.

**Fila caliente:** la reclamación del worker actualiza la misma fila bajo su lock; el `UPDATE` de la API espera como
mucho lo que dura una reclamación. Agotado el `lock_timeout` ⇒ `503 unavailable` y el cliente revierte con marca de
error (ui-feedback §3).

**Lo que ya descarga termina** (ADR-0028 §1): pausar no toca jobs.

### 2.5 Que el Listener lo vea en vivo

Pausar no sube el contador de versión de ningún usuario (no escribe tablas de descargas), así que con lo de M19 el
texto «Downloads are paused by the administrator» llegaría con la relectura de 30 s. Al recibir `melora_scheduler`, la
API **marca sucios todos los hubs de usuario** conectados (≤ 200 streams, ADR-0027 §1) además del admin. Cada hub
relee su proyección; si cambió `queue_wait`, envía `downloads.changed` con la **misma** `version` (el cliente la acepta:
`>=`, ADR-0027 §4). Lo mismo vale para la entrada y salida del freno (`slowed_down` / `one_at_a_time`), que hoy
tampoco llegaba en vivo. Va en el Anexo A.

### 2.6 Auditoría

| `AuditAction` | `action` | Detalle |
|---|---|---|
| `DOWNLOADS_QUEUE_PAUSED` | `downloads.queue.paused` | sin detalle; actor = quien pausa |
| `DOWNLOADS_QUEUE_RESUMED` | `downloads.queue.resumed` | `paused_for_s` (entero) `[PROPIO]` |

### 2.7 Evento

`admin.downloads_queue.changed` (por `melora_scheduler` y por el disparador en proceso) a los admins con interés;
`downloads.changed` a los Listener cuya fila cambió de texto.

### 2.8 Criterios de aceptación (emulador)

1. Admin activa el interruptor ⇒ hoja 03 (o diálogo D03); «Cancel» no cambia nada; «Pause downloads» ⇒ el
   interruptor cambia en ≤ 100 ms, aparece la nota azul de 04 y «paused by {admin} at {hora local}».
2. Lo que estaba descargando termina; no empieza nada nuevo (esperar 2 min con cola).
3. En el otro dispositivo, Listener con Downloads abierto: sus filas en cola pasan a «Downloads are paused by the
   administrator» **sin refrescar** (marco 09).
4. Un segundo admin con la cola abierta ve el cambio en vivo.
5. Reanudar no pregunta; las descargas arrancan solas.
6. Con la base parada, pausar ⇒ el interruptor vuelve atrás con marca de error persistente.
7. El registro de auditoría muestra «paused» y «resumed» con el actor y sin ninguna cuenta más.

### 2.9 Pruebas obligatorias

| Prueba | Mutación |
|---|---|
| Pausar dos veces no cambia `paused_at` ni `paused_by` de la primera | quitar `AND admin_paused_at IS NULL` |
| El no-op no audita | auditar siempre |
| Fallo de auditoría ⇒ `503` y la fila no cambia | auditoría fuera de la transacción |
| Listener ⇒ `403` en `PUT` y `DELETE` | usar `downloads.queue.read` en la escritura |
| La pausa no toca `user_scheduler_state.paused_at` ni `brake_*` | reanudar también limpia el freno |
| `ck_acquisition_scheduler_paused_by` rechaza `paused_by` sin `paused_at` | (prueba de migración) |
| Integración (I2): con la cola en pausa, `melora_claim_jobs` devuelve la centinela y un job `queued` no se reclama; tras reanudar, sí | quitar la pausa del `IF` (en una copia en scratchpad) |
| Integración (I2): un hub de Listener recibe `downloads.changed` con `queue_wait = paused_by_admin` tras pausar | no marcar sucios los hubs de usuario |

---

## 3. M24c-3 · Concurrencia

### 3.1 Alcance

Marco 06 / D06: chips 1-4, aviso de riesgo, «Save» y «Cancel» (D-344). El 4 es propio y no está medido (D-343 P6).

### 3.2 Migración (fusionada en la 0067)

**Ya está hecha.** Por D-345 esta migración se fusionó en la 0067 (`0067_queue_admin_writes`), aplicada a `melora` con
M24c-2. M24c-3 no lleva migración. Lo que sigue queda como referencia de lo que hace la 0067 para el paralelismo:

```sql
UPDATE public.acquisition_scheduler SET max_parallel_jobs = 4 WHERE max_parallel_jobs > 4;
ALTER TABLE public.acquisition_scheduler
  DROP CONSTRAINT ck_acquisition_scheduler_max_parallel_jobs,   -- verificado: 0035:119, CHECK (>= 1)
  ADD CONSTRAINT ck_acquisition_scheduler_max_parallel_jobs CHECK (max_parallel_jobs BETWEEN 1 AND 4);
GRANT UPDATE (max_parallel_jobs) ON public.acquisition_scheduler TO melora_app;
```

El `UPDATE` previo recorta cualquier valor manual mayor, para que el `ADD CONSTRAINT` no falle en una instancia
existente. El `downgrade` restaura el `CHECK ≥ 1` y no deshace el recorte (anotado).

### 3.3 Contrato · `PUT /api/v1/admin/downloads/settings/max-parallel-jobs`

`downloads.settings.manage`. Cuerpo `{ "value": 3 }`. `200` con `{ "max_parallel_jobs": 3, "max_parallel_jobs_limit": 4 }`,
`no-store`. `value` fuera de 1..4 o no entero ⇒ `422 downloads.max_parallel_jobs_out_of_range`. Mismo valor ⇒ `200`
sin auditar.

El valor actual ya va en el `GET` de §1.3 (lo lee quien tiene `downloads.queue.read`; en los paquetes de hoy,
quien tiene `settings.manage` también lo tiene).

### 3.4 Transacción

`lock_timeout` 5 s; `SELECT max_parallel_jobs … FOR UPDATE`; si igual, `COMMIT`; si no, `UPDATE`, auditoría estricta,
`COMMIT`. El trigger 0066 avisa. **Efecto:** desde la siguiente reclamación (`0037:174`); bajarlo **no aborta** lo que
ya corre: el `cap` impide reclamar hasta que `in_flight < cap` (`0037:242`). Con freno activo el `cap` sigue siendo 1
(`0037:174`) haya el valor que haya.

### 3.5 Auditoría

`DOWNLOADS_MAX_PARALLEL_JOBS_CHANGED` = `downloads.settings.max_parallel_jobs.changed`, detalle `{ "from": 2, "to": 3 }`.

### 3.6 Criterios de aceptación (emulador)

1. Tocar la fila abre 06/D06 con el chip actual marcado; «Cancel» no cambia nada.
2. Elegir 3 y «Save» ⇒ el valor de la fila cambia en ≤ 100 ms; con cola suficiente, hasta 3 descargas a la vez.
3. Bajar a 1 con 3 corriendo ⇒ las 3 terminan; después, una cada vez.
4. Otro admin ve el valor nuevo en vivo.

### 3.7 Pruebas obligatorias

| Prueba | Mutación |
|---|---|
| `value = 5` ⇒ `422` y la base no cambia | validar `≥ 1` sólo |
| La base rechaza 5 aunque la ruta no valide (`CHECK`) | quitar el `CHECK` de 0068 (copia) |
| Sin `downloads.settings.manage` ⇒ `403` aunque tenga `queue.manage` | comprobar `queue.manage` |
| Mismo valor no audita | auditar siempre |
| Migración: con 7 sembrado, 0068 lo deja en 4 y aplica | quitar el `UPDATE` previo |

---

## 4. M24c-4 · Detalle de una cuenta

### 4.1 Alcance

Marco 05 / D05 **sin** los botones de prioridad (llegan en M24c-7): cabecera con el nombre, «Downloads this account
has waiting or running on the server.», grupos «Downloading» (con barra y %) y «Queued». En escritorio, panel
derecho con la cuenta resaltada (D-344).

### 4.2 Contrato · `GET /api/v1/admin/downloads/queue/accounts/{user_id}`

`downloads.queue.read`. **Efecto lateral:** registra el interés `(session_id → "account:{user_id}")`, 90 s,
**reemplazando** el anterior de esa sesión (uno a la vez).

**Precisiones del 2026-11-11** (resuelven lo marcado `[A VERIFICAR]` y lo que la especificación no decía):
- **Segunda anotación, aparte de la de la cola.** En D05 la tabla y el panel se ven a la vez, así que el interés por
  una cuenta es un registro propio (`AdminAccountInterest`: sesión → actor y cuenta mirada). Lo de «reemplazando»
  aplica dentro de ese registro: abrir otra cuenta sustituye la anterior, pero no toca el interés por la cola. Lo
  borran los mismos caminos que el de la cola: `account.permissions_changed`, `account.status_changed`,
  `session.revoked`, `on_listening` y el cierre.
- **Registro igual que la cola.** `?register` (por defecto `true`) y relectura del permiso tras anotar
  (`_recheck_permission_after_noting`); si falla, se olvida la anotación. El cliente vuelve a leer cada 30 s mientras
  la ficha esté abierta, para que no caduque a los 90 s.
- **Mismos predicados que la lista.** Se usan `_RUNNING_STATES_SQL`, `_WAITING_STATES_SQL` y
  `jr.state IN ('active','paused')` de `acquisition/admin_queue.py`, para que «N jobs» de la lista coincida con las
  filas de la ficha.
- **`state` sale del job, no de la fila.** La proyección visible de la fila convierte la pausa propia en `queued` y
  delataría estado privado (Q5). Ninguna respuesta ni evento lleva la `version` de las descargas del usuario.
- **`prioritised`** = `acquisition_job.admin_priority IS NOT NULL`. La columna ya existe; el botón llega en M24c-7.
- **`no-store`** ya lo cubre el prefijo `/api/v1/admin/downloads/` de `response_headers.py`.

`200`, `no-store`:

```json
{
  "account": { "user_id": "…", "display_name": "joel", "username": "joel" },
  "jobs": [
    { "job_id": "…", "track_id": "…", "title": "Thunderstruck", "artist": "AC/DC",
      "artwork": { … }, "state": "downloading", "progress": { "bytes_done": 0, "bytes_total": null },
      "prioritised": false }
  ],
  "generated_at": "…"
}
```

- `jobs`: los jobs vivos (Downloading ∪ Queued, §0.4) con un solicitante vivo de **esa** cuenta. `state` ∈
  `downloading` | `queued` (validating se pinta como downloading; requested/resolving como queued) `[PROPIO]`.
- **Sin** nº de solicitantes, sin otras cuentas, sin `origin`, sin si la cuenta lo tiene en pausa propia
  `[PROPIO: la pausa propia es estado privado; §10 Q5]`.
- `artwork`: misma forma firmada que las filas de descargas `[A VERIFICAR]`, firmada para la sesión del admin.
- Orden: Downloading primero; en Queued, `prioritised` primero y luego el orden de la cola de **esa cuenta**
  (`effective_rank`), que es lo que el usuario ve en su Downloads.
- `404 users.not_found` si la cuenta no existe; cuenta sin jobs ⇒ `200` con `jobs: []` (el cliente vuelve a la lista).
- `progress`: el punto de memoria de ADR-0027 §5 si el job está en `downloading`, si no el de la fila.

### 4.3 Tiempo real

- `admin.downloads_account.changed` — el cuerpo del `GET` — a las sesiones con interés en esa cuenta, con las mismas
  reglas de §1.4 y §1.6. Como en la cola, el permiso **no** se relee al enviar: lo garantizan la relectura tras anotar
  y el borrado por evento (§1.6.1).
  - **Carátula sin firmar en el evento.** La firma lleva sesión, *nonce* y caducidad, así que un cuerpo no sirve para
    varias sesiones. El evento lleva `artwork` sin `url` ni `expires_at` (`unsigned_artwork`), igual que los eventos
    de descargas. El cliente conserva la `url` de la última lectura cuando el `artwork_id` coincide; una carátula
    nueva muestra el blurhash hasta la siguiente lectura.
  - **Comparación para no repetir:** un `_last_sent` **por cuenta**, que ignora `generated_at`, los campos firmados y
    los de progreso (el progreso va por su propio evento).
  - Hub hermano del de la cola, sin modificar `AdminQueueHub`, que ya está aprobado. El cuerpo sale del mismo lector
    que el `GET`.
  - **La primera foto es el `GET`.** El hub siembra esa foto al registrar, o hace un primer envío, para que el
    progreso fluya desde el principio sin esperar a otro cambio.
- `admin.download.progress` — `{ job_id, attempt, seq, bytes_done, bytes_total, phase }`, la forma de
  `download.progress` sin `version` — sólo a sesiones con interés en una cuenta cuya última foto enviada contiene ese
  job en `downloading`. Mismo orden por `(attempt, seq)` (ADR-0027 §4).
- Hoy el progreso sólo se enruta a filas propias (ADR-0027 §3); esta es la ampliación del Anexo A.
- Ese enrutado **no** reutiliza el filtro `is_paused_by_you` de `UserHub.deliver_progress`: lo que importa es el
  estado del job, no la pausa propia.
- Cliente: descarta todo evento cuyo `account.user_id` no sea el de la ficha que muestra, y sella la sesión como la
  cola. «Vacía ⇒ vuelve a la lista» sólo con un `200` cargado y vacío, nunca por un error, y con aviso según la
  guía de feedback.

### 4.4 Auditoría

Ninguna (lectura). `[PROPIO]` Alternativa: auditar «admin viewed account queue»; se descarta porque M24a no audita
lecturas de la ficha de usuario `[A VERIFICAR]`.

### 4.5 Criterios de aceptación (emulador)

1. Tocar «joel» abre 05/D05 con sus descargas; la barra avanza en vivo.
2. Una pista compartida por joel y marta aparece en las dos fichas sin ninguna marca de compartida.
3. Cuando joel termina su última descarga, la ficha queda vacía y vuelve a la lista `[PROPIO]`.
4. Un Listener con `curl` al `GET` ⇒ `403`.

### 4.6 Pruebas obligatorias

| Prueba | Mutación |
|---|---|
| La respuesta no tiene ninguna clave con nº de solicitantes ni otras cuentas | añadir `requester_count` |
| Un job de marta no aparece en la ficha de joel | filtrar por job y no por solicitante |
| El progreso de un job se envía sólo a la sesión con interés en una cuenta que lo tiene | enrutar a todas las sesiones admin |
| Cambiar de cuenta reemplaza el interés: la anterior deja de recibir | acumular intereses |
| Fila `cancelled` de joel sobre un job vivo de marta no aparece en joel | usar `state <> 'cancelled'` mal (`IN` incompleto) |

---

## 5. M24c-5 · §13: el «Try again» de un usuario no toca a los demás

### 5.1 El defecto, medido

`service.py:643-660`: sin job vivo y con un `failed` previo de este usuario y `on_failed = retry`, se llama a
`store.retry_failed_job` (`store.py:422-446`), que pone **el mismo job** en `queued`. Consecuencias:

1. **Privacidad (D-34, D-83):** todo otro solicitante no `cancelled` de ese job ve su fila pasar de `failed` a
   `queued`/`downloading` sin haber hecho nada (el trigger de `acquisition_job` sube su contador, ADR-0027 §2). Eso le
   dice que **otra cuenta pidió la misma pista** y cuándo.
2. **Cuota (D-57, ADR-0005 §5.7):** esos otros solicitantes vuelven a contar en `count_active_requests`
   (`store.py:301`, solicitudes vivas sobre jobs no terminales) **sin pasar por su `_enforce_quota`**
   (`service.py:909`). Un usuario en su tope puede quedarse sin poder pedir nada por el reintento de otro.
3. También vuelven a la **equidad**: entran en `active_ids` de la reclamación (`0037:185-191`) y su reloj virtual
   paga el servicio que pidió otro.

### 5.2 Recomendación: un job nuevo para quien reintenta (opción B)

En la rama `previous_failure is not None` (sin job vivo):

1. Cerrar **la fila del que reintenta** en el job fallido: `job_requester.state = 'cancelled'`, `resolved_at = now()`
   (es lo que ya hace cancelar un `failed`, que «limpia el te falló antes», ADR-0005 §1 nota de M13). Las filas de los
   demás **no se tocan**.
2. `create_job_if_absent` como en la rama `else` (`service.py:662`): job nuevo en `queued`, con su
   `first_eligible_at`; carrera perdida ⇒ converger con el ganador (ya está escrito, `service.py:675-684`).
3. Adjuntar al que reintenta (`attach_requester`) con su `origin`.
4. Los items de lote del que reintenta se reapuntan solos: el camino de lote ya hace
   `job_id = COALESCE(:job_id, job_id)` con el job que devuelve el pipeline (`bulk_store.py:915`) `[A VERIFICAR que
   ese UPDATE alcanza la rama de reintento suelto y que no queda ningún item suyo apuntando al job viejo en estado
   `failed`]`.

La cuota ya se ha comprobado antes (`service.py:621`) **sólo** para el que reintenta, que es el único que entra.
Los demás siguen viendo su `failed` con «Try again». Si el job nuevo acaba en `available`, la pista pasa a
`AVAILABLE` para todo el mundo (ADR-0005 §3, D-83), que no delata a nadie. Si otro pulsa después «Try again»
mientras el job nuevo vive, converge en él por la rama de `live_job` (`service.py:623-641`), pasando por **su**
cuota: el comportamiento ya existente.

**Sin migración**: no hay estado nuevo; el índice único parcial sólo cubre no terminales, y un `failed` lo es
(ADR-0005 §1), así que job viejo `failed` + job nuevo `queued` para la misma variante es legal. El historial de
intentos del viejo queda con el viejo, que es correcto: era otro intento.

#### 5.2.1 Precisiones del 2026-11-11 (verificación antes de implementar)

Las marcas «A VERIFICAR» se resolvieron leyendo el código (servidor y cliente, informes de solo lectura). Cambian el
diseño en tres puntos:

1. **Se cierran todas las filas fallidas propias de la variante, no solo `previous_failure`.** Hoy ya puede haber
   varias filas no `cancelled` de un usuario sobre jobs `failed` de la misma variante. Pasa, por ejemplo, cuando un
   reintento converge en el job vivo de otro y ese job falla después. Si solo se cerrara la más reciente, la otra
   reaparecería como fila fallida (y como «fallo previo») al terminar el intento nuevo sin asset. El cierre se hace
   también en la rama que converge con un job vivo (`service.py:623-641`).
2. **Items de lote.** Ningún lote llega a esta rama, porque toda admisión de lote usa `on_failed = SKIP`
   (`bulk_service.py:757-764`, `import_batch.py:201-208`). Pero un item **`active`** del usuario puede seguir
   apuntando al job viejo hasta que el drenador lo asiente, y entonces el lote se cerraría como fallido mientras el
   reintento corre. Por eso, en la misma transacción, esos items se reapuntan al job destino y se recalcula
   `recompute_effective_rank`. Los items `failed` no se tocan: el job vivo les gana en `merge_download_rows`, y cuando
   la pista pasa a la pool, la comprobación de asset los oculta.
3. **Cliente: sin cambios.** Las filas se casan por `track|variant` (`downloads_responses.dart:683-696`), y el
   reintento solo usa `version` de la respuesta y relee la lista. El reintento externo sondea el `job_id` de la
   respuesta. **Condición para el servidor:** cerrar la fila vieja y crear la nueva en **una** transacción, para que el
   usuario reciba un solo evento. Una baja enviada aparte y con versión mayor que el alta borraría la fila nueva
   (`download_sync_store.dart:514-527`).

Además, `store.retry_failed_job` se queda sin uso y se **retira**, y se corrigen los comentarios que suponían el
reencolado (`store.py:1118-1121` y `:1268-1271`, `service.py:201-207` y `:644-653`). El reintento administrativo de
M24c-6 escribe el suyo. La enmienda de ADR-0005 está aplicada (sección «Enmienda 2026-11-11»).

Troceado:

| Pieza | Agente | Qué incluye |
|---|---|---|
| S6a | `server-engineer` | Rama de reintento y cierre de filas, en las dos ramas, con sus pruebas unitarias |
| S6b | `server-engineer` | Reapuntar los items de lote, con sus pruebas unitarias |
| I5 | `test-verifier` | Integración de §5.7 |

### 5.3 Alternativa: reencolar el mismo job y apartar a los demás (opción A)

Mantener `retry_failed_job`, y en la misma transacción pasar a los demás solicitantes vivos a un estado nuevo
`failed_detached` de `job_requester` que la proyección pinte como `failed`. Por qué no:

- exige migración del `CHECK` de `job_requester.state` y tocar las **seis** consultas que distinguen vivo de cerrado
  (`models.py:103-106` lo advierte) y la proyección de filas;
- si el job reencolado acaba en `available`, esos solicitantes apartados ven su fila `failed` mientras la pista ya es
  `AVAILABLE`, o hay que reconciliar;
- y conserva en una sola fila de job dos verdades distintas (falló para unos, descarga para otros), que es lo que
  ADR-0005 §2 evita con «el job es un objeto compartido».

Descartada también la **opción C** (reencolar para todos pero pasar a cada uno por su `_enforce_quota`): arregla la
cuota y deja intacta la fuga de privacidad.

### 5.4 Contrato

Sin cambios de forma en `POST /me/downloads` ni en el camino de lote: `201` con `job_id` (el **nuevo**), `created:
true` (ahora cierto en sentido literal). Cambia el `job_id` respecto al del fallo: `[A VERIFICAR]` que el cliente no
casa la fila por `job_id` antiguo (la clave de fila es la de `merge_download_rows`, ADR-0027 §4) y que el `version`
de la respuesta sube.

### 5.5 Auditoría y eventos

Sin auditoría (acción del propio usuario, como hoy). Eventos: sólo el contador del que reintenta sube (cierre de su
fila vieja + fila nueva, una transacción). **Ningún** otro contador sube; es la prueba principal.

### 5.6 Criterios de aceptación (emulador)

1. Listener A y Listener B piden la misma pista; falla (forzar con el procedimiento de prueba de M13). Los dos ven
   `failed`.
2. A pulsa «Try again»: A ve su fila en cola/descargando. **B, con Downloads abierto, sigue viendo `failed` sin
   cambio** durante toda la descarga de A.
3. Al terminar, B ve la pista disponible (como cualquier pista de la pool).
4. B pulsa «Try again» mientras la de A sigue viva ⇒ B se une a la descarga de A (no se crea un tercer job).

### 5.7 Pruebas obligatorias

| Prueba | Mutación |
|---|---|
| Tras el reintento de A, la fila `job_requester` de B en el job viejo sigue igual y el job viejo sigue `failed` | volver a llamar a `retry_failed_job` |
| El contador de versión de B **no** sube por el reintento de A | (misma) |
| `count_active_requests(B)` no cambia | (misma) |
| A queda con exactamente una fila viva, en el job nuevo, y su fila del viejo `cancelled` | no cerrar la fila vieja (A vería dos filas) |
| B reintenta con el job de A vivo ⇒ converge, y con B en su cuota ⇒ rechazo de cuota | crear siempre job nuevo |
| Integración (I5), dos transacciones concurrentes de A y B reintentando el mismo fallo ⇒ un único job vivo | quitar la convergencia tras la carrera |

### 5.8 Enmienda propuesta de ADR-0005 §8 (borrador para el ADR, no aplicada)

> **Enmienda M24c (2026-11-xx, D-nnn): reintento manual de un job `failed` compartido.** El «Reintento manual» de
> un **solicitante** ya no reencola el job `failed`: cierra **su** fila (`cancelled`) sobre ese job y entra por el
> pipeline del §3 como una petición nueva, que crea un job o converge con el vivo. El job `failed` se queda como está
> para los demás solicitantes, que conservan su «Try again». Motivo: reencolar el job de todos cambiaba la fila de
> otros usuarios sin acción suya (fuga de D-34/D-83) y los devolvía a la cuota (§5.7) y a la equidad (§5) sin pasar
> por su admisión (`docs/improvements.md` §28.13). El reencolado **del mismo job** queda reservado al reintento
> **administrativo**, que afecta a todos los solicitantes a la vez y a propósito (M24c-6). La frase «Si el job
> terminal ya no admite reencolado… se crea uno nuevo por el camino normal del §3» pasa a ser el caso general del
> solicitante.

---

## 6. M24c-6 · Reintento masivo

### 6.1 Alcance

Marcos 07, 08 / D07, D08: «Retry failed jobs» con «N can be retried»; confirmación «Retry N failed downloads?»,
«They go back to the queue of the accounts that asked for them.», «{M} more failed for good … won't be retried.»;
deshabilitado con «No failed downloads» (D-344). Excluye los fallos permanentes (D-343 P5).

**Por qué aquí sí se reencola para todos:** el texto aprobado lo dice — vuelven a la cola **de las cuentas que las
pidieron** —, y una acción del administrador sobre **todos** los fallidos no delata a ningún usuario ante otro:
ningún Listener puede deducir de su fila que otra cuenta pidió la pista, porque la causa es el admin y le pasa igual
a quien la pidió solo.

### 6.2 Contrato · `POST /api/v1/admin/downloads/failed-jobs/retry`

`downloads.queue.manage`. Cuerpo `{ "expected": 7 }` — el número que mostró la confirmación.

- `200` `{ "retried_jobs": 7, "requesters": 9 }`, `no-store`.
- `409 downloads.retry_count_changed` con `{ "retryable_failed": 8 }` si al bloquear el conjunto ya no es `expected`
  `[PROPIO]`: D-343 pide «el número exacto», y reintentar 8 tras confirmar 7 no lo es. El cliente reabre la
  confirmación con el número nuevo.
- `expected = 0` o conjunto vacío ⇒ `200` con ceros, sin auditar.
- Tope `[PROPIO]`: 1000 jobs por llamada; por encima ⇒ `422 downloads.retry_too_many` (no se espera en una
  instancia personal; evita una transacción sin acotar).

### 6.3 Transacción

`READ COMMITTED`, `lock_timeout` 5 s:

1. `SELECT id, track_id, variant_key FROM acquisition_job WHERE state = 'failed' AND failure_class = ANY(:retryable)
   AND EXISTS (solicitante no cancelled) ORDER BY id FOR UPDATE` (orden por `id`: el mismo para todo escritor que
   bloquee varios jobs, sin ciclos `[A VERIFICAR contra el orden de ADR-0028 §2.5]`).
2. Si el número ≠ `expected` ⇒ `ROLLBACK` y `409`.
3. Para cada job F:
   - **¿Hay un job vivo L para `(track_id, variant_key)`?** (lo pidió alguien después del fallo). Entonces **no** se
     reencola F (el `UPDATE` a `queued` violaría el índice único parcial y abortaría todo el lote): se adjunta cada
     solicitante no cancelado de F a L conservando su estado (`active`/`paused`) y su `origin`, y se cierran sus filas
     en F. **Este caso sí puede delatar** que otro pidió la pista después (§10 Q4).
   - Si no: `retry_failed_job(F)` (`store.py:422`), que ya filtra `WHERE state = 'failed'`.
   - Los items de lote de esos solicitantes que apunten a F en estado `failed` vuelven a `active` y se reapuntan si
     hizo falta L `[A VERIFICAR estados y columnas de bulk_download_item y quién los proyecta]`.
4. **Cuota:** el reintento administrativo **no** pasa por `_enforce_quota` de cada solicitante `[PROPIO, §10 Q3]`: es
   una decisión del admin sobre la instancia (ADR-0005 §8: «para un administrador de forma masiva») y queda en la
   auditoría con el número.
5. Auditoría estricta y `COMMIT`. Los triggers de M19 suben los contadores de cada solicitante; el admin se entera por
   el disparador en proceso.

#### 6.3.1 Precisiones del 2026-11-11 (verificación antes de implementar, tras M24c-5)

Esta sección **sustituye a §6.3** donde se contradigan. §6.3 se escribió antes de M24c-5, que retiró
`retry_failed_job`. La verificación (orquestador, 2026-11-11) encontró cuatro cosas que cambian el diseño:

- **Un tercero puede crear L en cualquier momento.** Basta con que cualquier cuenta V pida la pista, y ningún bloqueo
  sobre F lo impide. Si el admin reencolara F en sitio, chocaría en `ux_acquisition_job_active_per_variant`
  (`0016:225-231`) con un `23505` que aborta el lote entero. Habría que añadir un `SAVEPOINT` por F.
- **El reencolado en sitio deja un hueco de versión.** El trigger de `acquisition_job` (`0034:50-60`) sólo avisa a
  los solicitantes `paused` cuando el estado nuevo es terminal. Con `failed → queued`, un solicitante en pausa no se
  entera.
- **La clave 5 tiene que ir primero.** Todo camino de usuario toma la clave 5 y después una fila de job
  (`find_live_job`, `store.py:216-221`). Un admin que bloquee jobs y luego pida claves 5 forma un ciclo.
- **El recuento cuenta pistas ya disponibles.** `_STATS_SQL` (`admin_queue.py:40-56`) cuenta un F aunque su pista ya
  esté disponible. Con M24c-5 eso es el camino normal: A reintenta, L termina y la fila de B sigue viva sobre F.
  `_LIST_OWN_FAILED_JOBS_SQL` (`store.py:1131-1141`) sí lo excluye.

**Decisión 1: siempre un job nuevo, nunca reencolar en sitio.** Por cada F:
1. `create_job_if_absent` o, si pierde la carrera, `find_live_job`, igual que M24c-5.
2. Se **mueven** al job destino los solicitantes no cancelados de F, con un SQL propio que copia `state`
   (`active`/`paused`), `origin`, `requested_at` y `loose_requested_at`. Si la fila ya existe, `ON CONFLICT … DO
   NOTHING`. No se usa `attach_requester`, porque fija `active` y perdería la pausa propia.
3. Se cierran las filas de F (`cancelled`). F se queda `failed`.
4. Se limpia `cancel_requested` del destino.
5. Por cada usuario movido se llama a `repoint_active_items_from_failed_jobs` y luego a `recompute_effective_rank`.

Por qué:
- Es un solo camino, hecho con piezas que M24c-5 ya probó en carrera.
- Con un L ajeno converge sin error, sin `SAVEPOINT` y sin resucitar el SQL de reencolado.
- Mover filas sube la versión de los pausados (es un `INSERT` en `job_requester`).
- Sin efecto visible:
  - la reclamación (`0037:265-319`) ordena por los `requested_at` de la solicitud, que se copian, y por
    `first_eligible_at`, que el reencolado viejo también ponía a `now()`;
  - `created_at` del job sólo cuenta para `admin_priority`, que aún no existe.
- Coste: el histórico de `failed` crece (§48m.1, ya anotado).
- **Cambia una frase de D-345 Q0 y de la enmienda de ADR-0005:** «el reencolado del mismo job queda solo para el
  reintento de admin» deja de ser cierto. Ningún camino reencola ya un `failed`.

**Decisión 2: un predicado único de «fallido».** Un job cuenta como fallido si cumple las tres condiciones:
- `j.state = 'failed'`;
- tiene algún solicitante no cancelado;
- su pista no está disponible: `NOT EXISTS` de `track_asset` con `audio_asset.state = 'available'`, la regla de
  `catalog/availability.py`.

Será «reintentable» si además su clase está en `RETRYABLE_FAILURES` (`models.py:172`). El predicado vive en un sitio
y lo usan `_STATS_SQL` y el POST. El `expected` del POST tiene que casar con la cifra que ve el admin.

**Esto cambia un número de la pantalla aprobada de M24c-1:** «Failed» ya no cuenta pistas que se pueden reproducir.
Hay que revisar (grep) las pruebas que fijan esos recuentos y cualquier otra lista o ficha admin que cuente fallidos.

**Decisión 3: transacción y bloqueos.** `READ COMMITTED`, `lock_timeout` 5 s y `require_active_with` primero. Después:
1. Lectura sin bloqueo de los pares (F, usuario) candidatos, con el predicado reintentable.
2. Tope de 1000 F ⇒ `422`.
3. `lock_active_request_quota` de cada usuario distinto, ordenados.
4. `SELECT … FOR UPDATE ORDER BY id` de esos F.
5. En una **sentencia nueva**, se vuelve a leer el conjunto de pares (F, usuario). Si difiere del paso 1 ⇒ `ROLLBACK`
   y `409 downloads.retry_count_changed`.
   - Se compara el **conjunto de pares**, no el número: un intercambio deja el número igual con un usuario sin
     bloquear.
   - Un `FOR UPDATE` que esperó no reevalúa el `EXISTS` de solicitantes; por eso hace falta la sentencia nueva.
6. Si el número de F ≠ `expected` ⇒ `409`.
7. Movimientos de la Decisión 1, auditoría y `COMMIT`.

Casos límite (revisión de M24c-6, 2026-11-11):
- Conjunto vacío y `expected = 0` ⇒ `200` con ceros, sin auditar.
- Cualquier otra discrepancia, incluido conjunto vacío con `expected > 0`, ⇒ `409` con el número actual: D-343 pide
  el número exacto.
- Si la primera lectura ya no casa con `expected`, el `409` sale **antes** de tomar ningún bloqueo.
- Si al perder la carrera de creación el job vivo termina antes de que `find_live_job` lo bloquee, no queda destino.
  Entonces se responde `503` «vuelve a intentarlo», como en M24c-5, y no un `500`.

El «Try again» de un solicitante de F queda serializado por su clave 5. La admisión de un tercero V sin relación con F
la resuelve la convergencia de `create_job_if_absent`.

**Decisión 4: los items de lote `failed` no se tocan,** como en §5.2.1 punto 2 (revivirlos exigiría
`reopen_finished_bulk`, que falla si hay otro lote activo de la misma lista). Los `active` que apuntan a F se reapuntan
al destino (punto 5 de la Decisión 1). El lote no cambia de estado.

**Decisión 5:** `requesters` cuenta las filas de `job_requester` no canceladas que se movieron.
- Respuesta: `{ "retried_jobs": F, "requesters": filas }`.
- Auditoría: `{ "jobs": F, "requesters": filas }`, sin ids.
- `audit_event.action` es `Text` sin `CHECK` (`0007:349`), así que no hace falta migración.

**Sin migración.** Los privilegios de `job_requester` y `bulk_download_item` ya son de tabla. No se escribe en
columnas nuevas de `acquisition_job`.

**Troceado (una pieza por encargo):**

| Pieza | Agente | Qué |
|---|---|---|
| S7a | server-engineer | predicado único de fallido y reintentable; `_STATS_SQL` lo usa; prueba con pista disponible; grep y ajuste de las pruebas que fijan recuentos |
| S7b | server-engineer | `store`: mover solicitantes de F a destino copiando estado, y cerrar F; unitarias |
| S7c | server-engineer | auditoría: `AuditAction`, `SummaryKey`, `ChangeSummary` y la lista fija de `test_audit_entry.py` |
| S7d | server-engineer | servicio, parte 1: selección, claves 5, `FOR UPDATE`, relectura de pares, `409` y `422`; unitarias |
| S7e | server-engineer | servicio, parte 2: por cada F, crear o converger, mover, reapuntar, recalcular rango y auditar; unitarias |
| S7f | server-engineer | ruta `POST /api/v1/admin/downloads/failed-jobs/retry` |
| I8a | test-verifier | integración: clases, `EXISTS`, `expected`, pausa conservada, L preexistente, versión de pausados |
| I8b | test-verifier | integración: carrera con el «Try again» de un solicitante |
| I8c | test-verifier | integración: carrera con la admisión de un tercero V |
| C6a | flutter-client-engineer | repositorio POST, resultado `409` y fixtures |
| C6b | flutter-client-engineer | fila interactiva, «Nothing to retry» (Q6) y cadenas |
| C6c | flutter-client-engineer | hoja 07/D07 con N y M, estado en vuelo, reapertura con `409` y aviso |

Antes de I8: diagnosticar §48m.6 (deadlock de la fixture `_clean_queue`), porque I8 la reutilizará.

### 6.4 Auditoría

`DOWNLOADS_FAILED_JOBS_RETRIED` = `downloads.failed_jobs.retried`, detalle `{ "jobs": 7, "requesters": 9 }`.
**Nunca** ids de usuario. Tampoco hay lista de ids de job.

**Regla única de auditoría de cola (orquestador, 2026-11-09):**
- Una acción sobre **un** job guarda su `job_id` como recurso, porque la acción es sobre ese job (§7.5).
- Una acción **masiva** guarda solo números: una lista de ids no aporta nada operativo y, con `job_requester`, ayuda
  a reconstruir quién pidió qué.

### 6.5 Criterios de aceptación (emulador)

1. Con fallos reintentables y permanentes sembrados (procedimiento de prueba), la fila dice «N can be retried» y la
   cifra «Failed» es N + M.
2. «Retry failed jobs» ⇒ 07/D07 con N y M; «Retry N» ⇒ la cifra Failed baja a M, Queued sube, en ≤ 2 s.
3. Cada Listener afectado ve su fila volver a la cola en vivo.
4. Sin fallidos reintentables ⇒ fila deshabilitada con «No failed downloads» (08). `[§10 Q6: con sólo permanentes]`.
5. Mientras la hoja está abierta, falla otra descarga ⇒ al confirmar, la hoja se reabre con el número nuevo.

### 6.6 Pruebas obligatorias

| Prueba | Mutación |
|---|---|
| Un `not_found` y un `poison` no se reintentan | quitar el filtro de clase |
| Un `failed` con todos los solicitantes `cancelled` no se reintenta | quitar el `EXISTS` |
| Con `expected` distinto ⇒ `409` y nada cambia | ignorar `expected` |
| Con un job vivo para la misma variante, no hay `IntegrityError`: los solicitantes se adjuntan a él | reencolar siempre |
| Un solicitante en pausa propia sigue `paused` tras el reintento | adjuntar como `active` |
| La auditoría lleva números y ningún uuid | registrar ids |
| Integración (I6): reintento masivo concurrente con un «Try again» de usuario sobre el mismo F ⇒ un único job vivo, sin error | quitar `FOR UPDATE` |

---

## 7. M24c-7 · Prioridad: «Download next» / «Remove priority»

### 7.1 Alcance

Marco 05 / D05 con los botones: «Download next» sólo en filas en cola; la fila priorizada sube la primera con la
etiqueta «Next», «Remove priority» y el resaltado de cambio en vivo; pie «"Download next" moves a track ahead of the
rest of the server queue.» (D-344). Sin arrastre ni niveles (D-343 P2).

### 7.2 Migración 0068

`GRANT UPDATE (admin_priority) ON public.acquisition_job TO melora_app;` — 0035 (D3-A2) la dejó fuera a propósito
hasta que tuviera escritor. El número es 0068 y no 0069: D-345 fusionó 0067 y 0068.

Verificado el 2026-11-12:
- `_verify_privileges` de 0035 solo se ejecuta dentro del `upgrade` de 0035, así que no choca con un `GRANT`
  posterior.
- La prueba que fija lo contrario es `tests/integration/test_scheduler_schema.py:466`
  (`test_melora_app_no_escribe_admin_priority_…`). Se invierte en la misma pieza.
- Las pruebas de permisos del worker (`test_worker_grants.py`, `tests/architecture/test_scheduler_worker_grants.py`)
  son de `melora_worker` y no se tocan.

### 7.3 Contratos

**`PUT /api/v1/admin/downloads/jobs/{job_id}/priority`** y **`DELETE …/priority`** — `downloads.queue.manage`.
Cuerpo vacío. `200` `{ "job_id": "…", "prioritised": true }`, `no-store`.

- Valor: **`admin_priority = 1`** fijo `[PROPIO]`: un único nivel (D-343 P2). Entre varios priorizados manda
  `created_at` (`0037:265`), o sea, el más antiguo primero. §10 Q7 si se quiere «el último pulsado primero».
- `404 downloads.job_not_found` si no existe **o no tiene ningún solicitante vivo** (no se confirma la existencia
  de jobs que nadie espera).
  - «Vivo» es `job_requester.state IN ('active', 'paused')`, el mismo conjunto que lista la ficha de cuenta
    (`admin_queue_account.py:51`).
  - Contar solo `active` daría 404 sobre una fila que el admin está viendo, y eso delataría la pausa propia, que es
    privada (D-345 Q5).
- `409 downloads.job_not_queued` si no está en `requested`/`resolving`/`queued` (ya descarga, aparcado o
  terminal). `DELETE` sobre uno que ya descarga sí se permite (quita la marca; no afecta al intento).
- Repetir ⇒ `200` sin auditar.

**Disponibilidad.** La ficha de cuenta (`GET` y la foto del hub) añade `download_next_available: bool`. Es `true` si
la reserva admin es mayor que 0, calculada con la misma expresión que la reclamación (0037):
- **`cap`:**
  - vale 1 si el freno sigue en vigor: `brake_level > 0` y **no** cumple ya la condición de olvido perezoso de
    `0037:147-155`;
  - si no, vale `max_parallel_jobs`.
- **Reserva:** `least(floor(cap × admin_priority_max_share), cap − 1) > 0`.

El cambio es aditivo, pero el parser del cliente no puede elegir tipo por la presencia de la clave.

Pausa y freno ya marcan sucio el hub de cuentas (`notify_scheduler_changed` → `mark_admin_account_dirty`), así que el
campo cambia en vivo.

### 7.4 Transacción

`SELECT … FROM acquisition_job WHERE id = :id FOR UPDATE` → comprobar estado y solicitante vivo → `UPDATE
admin_priority` → auditoría → `COMMIT` → marcar sucio el hub admin en proceso (el trigger de M19 sobre
`acquisition_job` **no** mira `admin_priority`, ADR-0027 §2, y está bien: ningún Listener debe enterarse).

**Lo que hace de verdad** (`0037:174-179`, `:248-269`): la prioridad sólo actúa por la **reserva admin**,
`admin_limit = least(floor(cap × admin_priority_max_share), cap − 1)`. Con `cap = 2` (por defecto) la reserva es 1:
el priorizado ocupa el primer hueco que se libere, por delante de la equidad. **Con `cap = 1` — concurrencia 1 o freno
activo — la reserva es 0 y «Download next» no tiene ningún efecto** (es la regla de D-231: la reserva nunca se lleva
todos los huecos).

Decisiones:
- **D-345 Q2.** Con la reserva a 0, «Download next» sale desactivado con «Needs more than one download at a time».
- **D-355.** Una fila que ya estaba priorizada conserva «Next» y «Remove priority». Bajo la etiqueta muestra «Waits
  until more than one download at a time». La marca vuelve a actuar sola cuando hay hueco.

**Cambio solo en `admin_priority`.** El hub de cuentas compara el cuerpo entero (`_comparable`), y `prioritised` va
en cada fila, así que la relectura emite el cambio aunque no suba ninguna versión de usuario.

Tampoco cuenta para el tope por usuario mientras corre (`0037:304`), por diseño (ADR-0005 §5.10).

### 7.5 Auditoría

| `AuditAction` | `action` | Recurso |
|---|---|---|
| `DOWNLOADS_JOB_PRIORITISED` | `downloads.job.prioritised` | `resource_type = acquisition_job`, `resource_id = job_id` |
| `DOWNLOADS_JOB_PRIORITY_REMOVED` | `downloads.job.priority_removed` | ídem |

**Sin `target_user`** aunque la acción se haga desde la ficha de una cuenta: anotarla diría «la cuenta X pidió esta
pista» (D-343 P10). El `job_id` es dato operativo que ya existe en la base; quien pueda unirlo a `job_requester` ya
tiene la base `[PROPIO]`.

### 7.6 Evento

`admin.downloads_account.changed` a las sesiones con interés en **cada** cuenta que tenga ese job (la fila sube con
«Next» en todas). Ningún evento de usuario.

### 7.7 Criterios de aceptación (emulador)

1. Con concurrencia 2 y cola de varias cuentas, «Download next» en una fila de luis ⇒ la fila sube con «Next» y el
   resaltado en ≤ 100 ms; es la siguiente en arrancar aunque a luis no le tocara.
2. «Remove priority» la devuelve a su sitio.
3. Una pista compartida priorizada aparece con «Next» en las fichas de las dos cuentas.
4. El Listener no ve ningún cambio en su Downloads salvo el arranque de la descarga.
5. Pulsar sobre una que acaba de empezar a descargar ⇒ marca de error persistente con su motivo, y la fila pasa a
   «Downloading».
6. Con concurrencia 1 (o con freno), «Download next» sale desactivado con «Needs more than one download at a time»
   (D-345 Q2). Una fila ya priorizada conserva «Next» con «Waits until more than one download at a time» (D-355).
   Al volver a 2, el aviso desaparece en vivo.

### 7.8 Pruebas obligatorias

| Prueba | Mutación |
|---|---|
| `PUT` sobre un job `downloading` ⇒ `409` | quitar la comprobación de estado |
| Job sin solicitantes vivos ⇒ `404` | quitar el `EXISTS` |
| La auditoría no lleva `target_user` | pasar la cuenta de la ficha |
| No sube el contador de versión de ningún solicitante | escribir también `state` |
| Integración (I7): con `cap = 2` y un job no prioritario corriendo, la siguiente reclamación elige el priorizado aunque otra cuenta tenga menor `V_u` | `DELETE` del grant (la ruta da `503`/error de permiso) |
| Integración (I7): `melora_app` puede escribir `admin_priority` con 0068 (se invierte la prueba de `test_scheduler_schema.py:466`) | quitar el `GRANT` |
| `download_next_available` es `false` con `cap = 1` y con el freno en vigor, y `true` con el freno ya olvidable | ignorar el olvido perezoso |
| Un job con solo solicitantes en pausa propia da `200`, no `404` | contar solo `active` |

---

## 8. Dependencias entre entregas

- 1 → todas (proyección, hub admin, registro de interés).
- 2 y 3 dependen de 0066 (aviso del planificador) para el vivo.
- 4 → 7 (los botones viven en el detalle).
- 5 → 6 obligatorio (D-343 P5).
- 6 reutiliza el `retry_failed_job` que 5 deja sólo para el admin; tras 5, `retry_failed_job` tiene **un** llamador.
- 2, 3 y 7 cambian privilegios de `melora_app`: cada una amplía la prueba de privilegios existente
  `[A VERIFICAR nombre]`.

## 9. Lo que no entra (D-343)

Cancelar descargas ajenas (P9), historial del freno (P7), otros ajustes del planificador (P13), arrastrar o niveles
(P2), «Clear finished» de escritorio (retirado, descubrimiento I17).

---

## 10. Decisiones abiertas para el owner

| # | Pregunta | Recomendación | Alternativa |
|---|---|---|---|
| **Q0** | **§13** (M24c-5) | **B: job nuevo para quien reintenta; los demás no cambian** (§5.2). Efecto visible: quien pulsa «Try again» recibe un `requested_at` nuevo, y como su cola se ordena por `COALESCE(loose_requested_at, requested_at)` (`0037:311`), **la pista pasa al final de su propia cola**. Las pruebas de M13 que fijan el `job_id` reintentado se actualizan, no se borran | A: reencolar y apartar a los demás con un estado nuevo (§5.3). Conserva el sitio en la cola, pero necesita migración del `CHECK` y tocar seis consultas |
| **Q1** | Texto de «paused by» si la cuenta que pausó se ha borrado | «paused by a deleted account at {hora}» `[PROPIO]` | «paused at {hora}» sin autor |
| **Q2** | «Download next» **no hace nada con concurrencia 1 o con el freno activo** (reserva 0, D-231), y el texto aprobado dice «moves a track ahead of the rest of the server queue» | Mantener D-231 y, con `cap = 1`, mostrar la acción deshabilitada con motivo «Needs more than one download at a time» `[PROPIO]` | Cambiar la reclamación para que con `cap = 1` el priorizado sea la cabeza (rompe la garantía antiinanición de D-231; es tocar 0037) |
| **Q3** | ¿El reintento masivo respeta la cuota de cada usuario? | No: es decisión del admin y se audita con el número | Sí, y los que estén en su tope se quedan fallidos (el número de la confirmación dejaría de ser exacto) |
| **Q4** | Reintento masivo con un job vivo posterior para la misma pista: adjuntar a los solicitantes del fallido al vivo **sí** les deja ver que alguien la pidió después | Aceptarlo: la causa visible es el admin, y la alternativa deja el fallo sin reintentar | Saltarse esos jobs y contarlos aparte en la confirmación |
| **Q5** | ¿El detalle de una cuenta muestra que la tiene en pausa propia? | No: es estado privado | Sí, con una etiqueta «Paused by them» |
| **Q6** | Con sólo fallos permanentes: la fila dice «No failed downloads» y la cifra «Failed» dice M > 0 | «Nothing to retry» cuando Failed > 0 y N = 0 `[PROPIO]`; «No failed downloads» sólo con Failed = 0 | Dejar el texto aprobado tal cual |
| **Q7** | Varios «Download next»: ¿el más antiguo primero o el último pulsado? | El más antiguo (un único nivel, sin tocar 0037) | El último (`admin_priority = max + 1`, que ya son niveles encubiertos) |
| **Q8** | `upstream_changed` cuenta como permanente; tras actualizar yt-dlp el admin no puede reintentarlos en bloque | Dejarlo así en M24c y anotarlo en mejoras | Incluirlo como reintentable sólo desde el admin |

## 11. Riesgos

1. **`admin_paused_by` sin FK** (M24c-2, §2.2): evitado el choque con el `TRUNCATE` de la prueba de arranque. El
   riesgo que queda es que el borrado de usuario no limpie la columna; lo cubre la prueba de S3.
2. **Permiso perdido en el canal admin. Resuelto sin ventana** (comprobado el 2026-11-09). M24a no revoca sesiones al
   cambiar el rol, pero cualquier cambio de permisos emite `account.permissions_changed`
   (`identity/account_events_notify.py`, `user_access_change.py:220,291`, `owner_transfer.py:209-210`), y el hub ya lo
   recibe por usuario (`realtime/hub.py:notify_account_event`). Al recibirlo, el hub admin **borra el registro de
   interés de todas las sesiones de ese usuario** y les exige volver a pedir el `GET`, que comprueba el permiso. Así no
   hacen falta ni la comprobación en cada envío ni la ventana de 30 s. Mutación obligatoria en I1: sin el borrado, un
   admin degradado sigue recibiendo eventos.
3. **Fila caliente** `acquisition_scheduler`: pausa y concurrencia esperan a la reclamación del worker; con
   `lock_timeout` de 5 s el peor caso es un `503`, no un bloqueo. Medirlo en I2.
4. **Marcar sucios todos los hubs** en cada `melora_scheduler` (§2.5): con 200 streams son 200 relecturas por cambio
   de freno o pausa. Son raros; si el freno oscila, el olvido y el `WHEN` lo acotan. Medir en I2.
5. **Huecos del aviso** de `melora_downloads` (jobs sólo con solicitantes en pausa, §1.4) dejan la vista admin hasta
   30 s atrasada en ese caso.
6. **§13, camino de lote**: el reapuntado de items depende de `bulk_store.py:915`; si algún camino de reintento no lo
   pasa, quedaría un item `failed` apuntando al job viejo y una fila doble.
7. **`retry_failed_job` y el índice único** (M24c-6): reencolar sin mirar si hay un job vivo aborta toda la
   transacción del lote al primer choque. Está cubierto en §6.3; es la prueba que más importa de esa entrega.
8. **El 4 de concurrencia no está medido** (D-343 P6); el freno lo amortigua (cap 1).
9. **`/me/bootstrap` y `permissions[]`**: si no lleva los tres permisos de descargas, C1 no puede decidir qué pintar y
   hace falta un campo aditivo (cuidado con discriminadores de `fromJson`, memoria «Aditivo no basta»).

---

## Anexo A · Borrador de enmienda de ADR-0027 (canal de tiempo real)

> **Enmienda M24c (2026-11-xx, D-nnn): eventos de administración de la cola.** Prevalece sobre «en M19 sólo transporta
> descargas» (§1), como la de M27.
>
> - **Canal nuevo `melora_scheduler`, sin carga**, emitido por un trigger `AFTER UPDATE` de `acquisition_scheduler`
>   filtrado a `admin_paused_at`, `max_parallel_jobs`, `brake_level`, `brake_until`, `brake_reason` (migración 0066).
>   Al recibirlo, la API marca sucios el hub admin **y todos los hubs de usuario** conectados, porque el `queue_wait`
>   de sus filas depende de la pausa y del freno; cada hub relee y sólo envía si cambió, con la `version` que tenga
>   (puede ser la misma; el cliente acepta `>=`, §4).
> - **Hub admin**, uno por proceso, relectura ≤ 1/s. Se marca sucio con `melora_downloads`, `melora_scheduler` y, en
>   proceso, tras el `COMMIT` de cualquier escritura admin de cola (válido por la réplica única, §10).
> - **Eventos nuevos**: `admin.downloads_queue.changed` (agregados), `admin.downloads_account.changed` (detalle de una
>   cuenta), `admin.download.progress` (progreso de un job de esa cuenta). Sin `version`; se ordenan por
>   `generated_at` o, el progreso, por `(attempt, seq)`.
> - **Entrega por registro de interés por sesión** (patrón de M27), anotado por `GET /admin/downloads/queue[/accounts/{id}]`,
>   caducidad 90 s, renovado por la relectura de 30 s del cliente. Una cuenta a la vez por sesión.
> - **Aislamiento**: un evento admin sólo sale hacia una sesión con interés anotado; quien no tiene
>   `downloads.queue.read` nunca entra en el registro, y perderlo lo borra (`account.permissions_changed` /
>   `status_changed`, relectura del permiso tras anotar, vaciado en la reconexión del listener). El progreso deja de ser exclusivo de las filas
>   propias **sólo** para esas sesiones y sólo para jobs de la cuenta que miran. Ningún evento de usuario lleva
>   cifras globales.
> - **Límite aceptado**: un cambio de job cuyos solicitantes están todos en pausa propia no avisa por
>   `melora_downloads`; la vista admin lo recoge con la relectura de 30 s.

## Anexo B · Borrador de enmienda de ADR-0005 §8

Ver §5.8.

## Anexo C · Borrador de enmienda de ADR-0028 §2.1

> **Enmienda M24c (2026-11-xx, D-nnn).** (1) `acquisition_scheduler` gana `admin_paused_by uuid NULL`, sin FK
> (choca con el `TRUNCATE` de la prueba de arranque; el borrado de usuario la limpia), con `CHECK (admin_paused_by IS NULL OR admin_paused_at IS NOT NULL)` (0067). La nota «Sin datos de
> usuario» se precisa: **sin datos de solicitantes**; el actor de la pausa es un dato administrativo que la UI
> necesita («paused by {admin} at {hora}», D-344) y que la retención de auditoría podría borrar con la pausa todavía
> puesta. (2) `max_parallel_jobs` pasa a `CHECK BETWEEN 1 AND 4` (D-343 P6, 0068). (3) `melora_app` gana
> `UPDATE (admin_paused_at, admin_paused_by, max_parallel_jobs)` sobre la tabla (0067, 0068) y `UPDATE
> (admin_priority)` sobre `acquisition_job` (0069), cerrando el «hasta M24c» de D3-A2. (4) «Qué queda abierto» 4-5:
> cerrados por M24c salvo el historial de salud, que pasa a mejoras (D-343 P7).
