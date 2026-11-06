# M24a · Estado técnico medido (2026-11-06)

Medido con lectura del código en HEAD `5e4d99dd`. Responde a Q-5, Q-10, Q-15, Q-16 y Q-17 de `m24a-inventory.md` §4. Todo lo de este documento está **medido**; lo **inferido** va marcado. Cada dato lleva la ruta a su fuente.

## Esquema (Q-16)

| Objeto | Estado | Fuente | GRANT a app/worker |
|---|---|---|---|
| `user_tombstone` | existe | `0007_audit.py:309-326` | app: sólo `SELECT`. El `INSERT` se revocó en `0009:146`. Worker: ninguno |
| `audit_event` | existe | `0007:345+`. FK de actor y objetivo a `app_user` con `ON DELETE RESTRICT` | app: `S/I/D`. El `UPDATE` de seudonimización se revocó en `0009:143-145`. Worker: `I/D` |
| Diario de reconciliación (D-104) | **no existe** | `0007:13-16`, fuera de alcance a propósito | — |
| `app_user.credential_state` | **no existe** | `0007:14` | — |
| `invitation` | **no existe** | ninguna migración | — |
| `user_permission_grant` | existe | `0005:84-95`. En la misma migración, `app_user.permissions_version` (`0005:74-82`) | app: sólo `SELECT` (`0005:113`) |
| Roles | columna `app_user.role` | CHECK `owner/admin/listener` (`0002:52,56`). Un único Owner (`0003`) | — |
| `app_user.status` | existe | CHECK `active/disabled` (`0002:53,57`) | app: `S/I/U/D` (`0002:98`) |

## Borrado de usuario (Q-5)

- `identity/user_deletion.py` hace todo en una transacción, en este orden:
  1. bloqueo con `FOR UPDATE`;
  2. rechazo si es el último Owner;
  3. registro de `users.delete`;
  4. tombstone;
  5. seudonimización;
  6. `DELETE` de las tablas de `USER_SCOPED_TABLES` y luego de `app_user`.
- Corre con `melora_owner` y sólo desde la CLI `delete-user`. El docstring (`:118-120`) dice que `melora_app` también puede; es **falso**, como demuestra `test_user_deletion.py:471`.
- A `melora_app` le falta:
  - `INSERT` en `user_tombstone`;
  - `UPDATE` de seudonimización en `audit_event`;
  - `DELETE` en `user_permission_grant`, `job_requester`, `user_scheduler_state`, `listen`, `playlist`, `personalization_settings` y `recommendation_item`.
- Hay funciones `SECURITY DEFINER` (`0007`, `0008`, `0033`-`0037`, `0050`), pero ninguna sirve para borrar usuarios ni crear tombstones. `0009:30-35` y `0012:30-36` recomiendan ese patrón para M24a.
- *Inferido:* aunque se den los `DELETE`, el tombstone y la seudonimización siguen bloqueados. La salida es una función `SECURITY DEFINER`, a decidir en un ADR.

## Propagación inmediata (Q-17)

- **No hay** caché con `LISTEN/NOTIFY` (ADR-0006 §5). La sesión (`session_validation.py:137-159`) y los permisos (`permission_store.py:33-34`) se leen de la base en cada petición.
- Un usuario desactivado se corta **en su siguiente petición HTTP** (`SESSION_REVOKED`, `:156-159`), y el refresh también lo comprueba. En `/events` se revalida cada 30 s (`event_stream.py:51,196-207`).
- Un cambio de rol o de permisos surte efecto en la siguiente petición. El cliente **no recibe aviso**: no hay `account.permissions_changed` (`realtime/hub.py:85-104`).
- *Inferido:* el «hasta 15 min» de Q-17 no aplica. Falta **empujar** el cambio al cliente. La caché que prometía ADR-0006 no hace falta mientras se lea de la base.

## Rutas públicas (Q-10)

- La lista cerrada está en `interfaces/http/public_endpoints.py:12-21`: `/server`, `/auth/login`, `/auth/refresh`, `/healthz` y el callback de Last.fm.
- `/auth/register` y `/invitations/preview` se retiraron en M5 (`:24-36`). `/auth/credential-reset/redeem` no existe.
- Las vigila `tests/architecture/test_session_enforcement.py:243-256`, que compara el conjunto exacto, junto con AT-4 en `test_capability_declarations.py:43`.

## Diario y auditoría (Q-15)

- El diario no tiene escritor ni formato.
- Acciones de auditoría que existen (`audit/entry.py:75-101`): `users.create`, `users.delete`, `auth.session.revoked`, `owner.break_glass`, `lastfm.unlinked`. **Faltan** `users.disable` y `users.role.change`.
- Permisos de catálogo que ya existen (`identity/permissions.py:70-77`): `users.read`, `users.manage`, `users.delete`, `users.roles.assign`, `users.roles.assign.admin`, `invitations.manage`.

## Endpoints

**Existen:**

- `GET /admin/audit`;
- `/admin/settings/audit-retention` (GET y PUT, con reautenticación);
- `/admin/status/storage`;
- `/me/bootstrap`;
- `/me/sessions` (listar, revocar una, revocar todas);
- `/auth/logout`;
- `/auth/reauth`;
- `/me/downloads/pause` y `/me/downloads/resume`;
- `/me/personalization/settings`;
- `/me/integrations/lastfm/*`.

**No existen:** `/admin/users*`, `/invitations*`, `/me/password`, `/me/profile`, `/me/avatar`, `/me/email` ni `/auth/register`. Hoy las altas y bajas sólo se hacen por CLI: `create-user`, `delete-user` y `break-glass`.

## Cliente

| Pantalla | Estado | Fuente |
|---|---|---|
| Admin › Users, Queue, Storage, Providers | **mock** | `admin_controller.dart:118-125`, `mock_admin.dart` |
| «3 accounts · 1 invite pending» | **mock** | `app_strings.dart:1558-1560` |
| Settings › Edit profile y Change password | stub | `_showNotInPreview` (`settings_screen.dart:152,212,239,294`) |
| Sessions y «Sign out all» | **real** | — |
| Fila 2FA | no existe | — |
| Usuario actual | mezcla del mock con `/me/bootstrap` | `session_controller.dart:1437` |
