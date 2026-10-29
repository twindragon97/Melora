# M21 · Revisión y auditoría (vincular Last.fm)

Especificación `docs/specifications/m21-lastfm-link.md` (D-288, D-289), ADR-0033 (aceptada con DM-3).

## Primera ronda (`bca877b7..0e66c6b6`)

**Servidor (code-reviewer): FAIL**, un bloqueante (B1) y una condición de cierre (B2), cinco menores.
**Cliente (code-reviewer): PASS** con cuatro menores y cuatro notas.
**Auditoría (security-auditor): PASS**, sin vulnerabilidades; un defecto funcional de severidad alta (el mismo B1).
Cifrado AES-256-GCM correcto (AAD con tabla/columna/fila/versión, nonce aleatorio, errores sin datos); el *callback*
devuelve la misma página en todos los casos y el token no llega a los registros; aislamiento y permisos mínimos
correctos; `url_launcher` sólo abre `https://www.last.fm/` con host exacto.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| B1 | ambos | El `cb` apunta a la raíz del servidor (`MELORA_PUBLIC_URL`) y no a `/api/v1/integrations/lastfm/callback`: el *callback* no se ejecutaba nunca | **Arreglar** (SF1) |
| B2 | revisión | El SQL de DM-2, D-288.6, DM-3, DM-9 y los permisos del worker no se han ejecutado contra la base | **Cerrar** con T-a/T-b/T-c y un caso con el rol worker |
| S-M1 | revisión | El conflicto D-288.6 se detecta por el texto del error, no por `constraint_name` | **Arreglar** (SF2) |
| S-M2 | revisión | Carrera `start`/`confirm`: 500 y `sk` perdida por choque de PK | **Arreglar** (SF2) |
| S-M3 / A-7 | ambos | Plazo de httpx por fase, no total; la transacción podía pasar de los 30 s y perder la `sk`; sin semáforo | **Arreglar** (SF1) |
| S-M4 | revisión | Sin *backoff* con Last.fm caído: el worker reintentaba cada 5 s | **Arreglar** (SF1) |
| S-M5 | revisión | `cancel`/`unlink` avisan aunque no hubiera nada | **Arreglar** (SF2) |
| A-2 | auditoría | `MELORA_LASTFM_API_KEY` no se retira del entorno | Aceptado y documentado: la clave de API es pública (viaja en cada URL de autorización) |
| A-m | auditoría | Fila indescifrable ⇒ 500 persistente en `GET /me/integrations/lastfm` | **Arreglar** (SF2): degradar a `not_linked` con `last_failure` |
| C-1 | cliente | DELETE bien y relectura mal: tarjeta contradictoria o silencio | **Arreglar** (CF1) |
| C-2 | cliente | «Copy link» copia la URL de autorización aunque fallara otra | **Arreglar** (CF1) |
| C-3 | cliente | «Manage apps» sin estado ocupado ni aviso | **Arreglar** (CF1) |
| C-4 | cliente | Home, Perfil y Ajustes tratan `unknown` (cargando) como «no vinculado» | **Arreglar** (CF2) |
| C-5 | cliente | El repositorio acepta `error.code` anidado, que el servidor no emite | **Arreglar** (CF2) |
| C-6 / C-7 | cliente | El respaldo puede no armarse si se reconstruye ya en `pending`; no se para tras `expires_at` | **Arreglar** (CF2) |
| C-8 | cliente | Doble lectura inicial | Aceptado (inocuo) |
| A-3h | auditoría | Oráculo de tiempo del *callback* con keep-alive | Aceptado: tokens aleatorios de 32 caracteres |
| S-nota | revisión | Diseño alternativo con arrendamiento (`claimed_until`) para no retener la conexión | Anotado; no se cambia en M21 |

## Segunda ronda (arreglos `976f4d8e..6465a857`)

**Revisión (code-reviewer): PASS.** Los 13 hallazgos de la primera ronda quedan cerrados; dos menores y cuatro notas.
**Auditoría (security-auditor): PASS**, sin vulnerabilidades; tres de severidad baja (disponibilidad). El `cb` sólo sale
de `MELORA_PUBLIC_URL` validada por el operador; el conflicto D-288.6 no revela al otro usuario y `LastFmLinkIntegrityError`
ya no lleva el DETAIL de PostgreSQL.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| R2-1 / L3 | ambos | Pendiente indescifrable: el worker lo reintenta cada 5 s durante 1 h; el estado guardado no coincide con el pintado | **Arreglar** (SF3a): `confirm_pending` cierra con `provider_error` |
| L1 / R2-n4,n5 | ambos | El tope de 12 s del cliente empieza tras las cabeceras: con Last.fm lento, `wait_for` vence, el hilo acaba bien y la `sk` se pierde; el usuario debe reiniciar | **Arreglar** (SF3b): tope total desde antes de la conexión, con margen bajo 15 s; corregir el comentario |
| L2 / R2-n3 | ambos | La plaza del semáforo se libera al cancelar, no al acabar el hilo: más de 4 hilos con Last.fm colgado | **Arreglar** (SF3b): liberar al terminar el hilo |
| R2-2 | revisión | «Manage apps» no cierra la hoja: el aviso y «Copy link» quedan tapados | **Arreglar** (CF3) |
| R2-n6 | revisión | El respaldo compara `expiresAt` con el reloj del cliente | Aceptado: sólo con desfase de reloj y canal caído; se recupera al volver al primer plano |
