# M21 — Vincular la cuenta de Last.fm: inventario de discovery

Fecha: 2026-10-29 · Agente: product-discovery (read-only) · Origen: D-287.
Completo (no se quedó corto de turnos). El protocolo **no** se re-verifica aquí: lo hace otro agente en paralelo;
se cita `docs/specifications/integrations/lastfm.md` (2026-09-12) y ADR-0012.

Abreviaturas: `M:` = `Melora UI-UX Design/Melora App.dc.html`, `D:` = `Melora App Desktop.dc.html`,
`OQ:` = `docs/discovery/open-questions.md`, `C:` = `MeloraClient/lib/`, `S:` = `MeloraServer/src/melora/`.

---

## 1. Tabla de capacidades y clasificación

Alcance de M21 (`docs/implementation-plan.md:133`): **vinculación**. Scrobbling y loved = M22 (`:134`), mixes = M23 (`:135`),
credenciales de proveedor en Administración = M24b (`:137`).

| # | Capacidad | Evidencia | Hito | Clase |
|---|---|---|---|---|
| 1 | Pantalla Last.fm (móvil) con tarjeta título/sub/3 ventajas/botón | M:655-672, M:1492-1503 · C:features/lastfm/lastfm_screen.dart | M21 | clear (visual) |
| 2 | Entrada «Last.fm · Connected/Not connected» en Perfil (móvil) | M:1481 · C:features/profile/profile_screen.dart:149-153 | M21 | clear |
| 3 | Fila «Last.fm · Scrobble everything you play · Connect» en Ajustes (escritorio), sin pantalla propia | D:1188 · C:features/settings/desktop_settings_screen.dart:102-106 (ya navega a la ruta) | M21 | clear (D-20 resuelve dónde vive) |
| 4 | Ruta `Ajustes → Cuentas vinculadas → Last.fm` en ambas plataformas | OQ:246 (D-20) · C:app/routing/routes.dart:92-93, mobile_router.dart:98, desktop_router.dart:165 | M21 | clear |
| 5 | Vincular: servidor pide token, cliente abre navegador del sistema, callback público + fallback «Ya he autorizado» + sondeo 1/30 s × 60 min | OQ:436-442 (D-42) · ADR-0012:99-130 · spec lastfm.md:87-114 | M21 | missing backend contract |
| 6 | Estado intermedio «vinculando» (navegador abierto, ventana de 60 min, cancelar, caducado, reabrir Last.fm) | **No existe en el HTML**: M:1505 y D:1188 son toggles instantáneos (OQ:1113) · C: solo la cadena `lastFmLinking` (app_strings.dart:1154) | M21 | ambiguous — **bloqueante** (P1) |
| 7 | Estado vinculado «Connected as {usuario}» | M:1494 · C:lastfm_controller.dart:36-44, domain/lastfm.dart:23 | M21 | clear (el `username` = `name` de `auth.getSession`, spec:330) |
| 8 | Estado error | **No existe en el HTML** · C:mock_lastfm.dart:51-55, lastfm_screen.dart:162,171 | M21 | ambiguous (copias y causas: token caducado, rechazo, Last.fm caído/HTTPS D-63, credenciales de instancia sin configurar) |
| 9 | Estado «integración no disponible en esta instancia» (sin `api_key`/secret configurados, error 26, HTTPS caído) | ADR-0012:310, :420 · OQ:591 (D-63) · spec R9 (lastfm.md:362) · HTML: nada | M21 | missing backend contract + ambiguous (P5) |
| 10 | «Sesión caducada» / revocada en Last.fm | HTML: nada. Mock: solo `error`. `sk` no caduca pero se puede revocar en Last.fm (spec R10, R13: lastfm.md:363,366). M21 no hace ninguna llamada con `sk` que lo detecte | M22 (primera escritura) | unsupported/unknown |
| 11 | Desvincular con confirmación | M:1501-1505 (botón «Disconnect», sin confirmación) · C:lastfm_screen.dart:178-197 (hoja de confirmación) | M21 | clear en efecto (D-66), ambiguous en copia (#12) |
| 12 | Distinguir «Desvincular de Melora» de «Revocar acceso en Last.fm» + enlace a gestionar apps de Last.fm; nunca «Access revoked» | OQ:608-612 (D-66) · C: `lastFmUnlinkConfirmBody` (app_strings.dart:1160-1161) no lo distingue ni enlaza | M21 | clear (decidido), falta en cliente |
| 13 | Efectos de desvincular en servidor: borrar `sk`, datos Last.fm, desactivar scrobbling/loved, invalidar mixes | OQ:610 (D-66) · OQ:204 (UI-Q47 «qué derivados se conservan» parcialmente abierta) | M21 (borrar `sk`+`username`); resto vacío hasta M22/M23 | clear para M21 |
| 14 | Refresco reactivo sin reiniciar (vincular/desvincular invalida dependientes) | OQ:193-204 (D-15), OQ:442 · ADR-0012:114 (SSE `account.link_changed`) · C:lastfm_controller.dart:79-82 (patrón existe con mocks) · S:realtime/hub.py:76-83 (no hay ese evento) | M21 | missing backend contract (evento SSE) |
| 15 | Retorno del navegador a la app (deep link) | OQ:219 (D-17 «retorno de integraciones externas como Last.fm») · ADR-0012:122 (el callback muestra página neutra; el cliente obtiene el estado por API/SSE) · C: sin `url_launcher` ni paquete de deep links (grep vacío en pubspec/lib) | M21 | ambiguous (¿hace falta deep link si hay SSE? P4) |
| 16 | Atribución textual en la pantalla Last.fm | OQ:501-503 (D-50), OQ:602-606 (D-65 provisional: crédito textual + enlaces de retorno, sin logo) · C:mock_lastfm.dart:8-18 (`null` a propósito), app_strings.dart:1189 («Music data and images from Last.fm», sin usar) | M21 | ambiguous (redacción, P3) |
| 17 | Aviso «requiere vincular» en Home con botón que lleva a Last.fm | OQ:186-187 (D-14) · C:home_screen.dart:137-151, 296-301; desktop_home_screen.dart:124-137, 443 · HTML: Home solo tiene «Because you played» tras `recoUnlocked` (M:181, M:1505) | M21 (el aviso refleja estado real) | clear |
| 18 | Estado «Personalization warming up» | OQ:492-499 (D-49) · C:domain/lastfm.dart:10, lastfm_controller.dart:66-71 | M23 | future |
| 19 | «Recently scrobbled» (3 filas) en la pantalla Last.fm | M:673-680, M:1503 · OQ:1116 (UI-Q46 abierta, no bloqueante) · C:lastfm_screen.dart:53-68 con `mock_lastfm.recentlyScrobbled` | M22 | future (en M21 se oculta o se vacía, P2) |
| 20 | Ventajas «Automatic scrobbling», «Recommendations on Home», «Your loved tracks in sync» | M:1496-1499 · C:lastfm_screen.dart:113-117 usa «Mixes made for you» en lugar de «loved in sync» (comentario :18-20 dice «no decidido», pero D-44 sí lo decidió) | M22/M23 | ambiguous en M21 — **bloqueante** (P2, promesas no ciertas aún) |
| 21 | Subtítulo vinculado «Melora sends every play to your profile» | M:1495 · C:app_strings.dart:1168-1169 | M22 | ambiguous en M21 (P2) |
| 22 | Scrobbling, Now Playing, outbox, criterio de escucha | OQ:444-450 (D-43), OQ:3532-3538 (D-167) | M22 | future |
| 23 | Loved bidireccional e importación inicial de loved | OQ:452-459 (D-44) · S:matching/models.py:84 ya reserva el origen | M22 | future |
| 24 | Mixes/recomendaciones, `RecommendationProvider`, atribución en mixes | OQ:160-188 (D-13, D-14) · C:ui/mix_card.dart:11 | M23 | future |
| 25 | Presupuesto de API (20/80, error 29) | OQ:614-618 (D-67) · ADR-0012:280-310 | M21 solo usa P0 (getToken/getSession/sondeo); el gestor completo pesa en M22/M23 | ambiguous (cuánto del gestor entra en M21; decisión de arquitectura, no de producto) |
| 26 | Caché ≤ 50 MB de datos de Last.fm | OQ:595-600 (D-64) | M22/M23 (M21 no cachea datos de Last.fm) | future |
| 27 | Credenciales de instancia (`api_key`, `shared_secret`) cifradas con `k_instance_secrets`; estados configurado/no/error | ADR-0012:97, :134 · OQ:317-323 (D-29) · C:mock_admin.dart:164-169 (fila «Last.fm» en Administración, mock) | Configuración: M21 (`implementation-plan.md:188` «M13 y M21 traen su propia configuración de proveedor»); UI de admin: M24b | missing backend contract (P5) |
| 28 | `sk` por usuario cifrada con `k_user_secrets`, AAD `(tabla, columna, id, key_version)` | ADR-0012:97 · S:platform/keyring.py:10-16 (AEAD de campos **no existe**; M21 es su primer consumidor), :93-94 (subclaves ya derivables) | M21 | missing backend contract |
| 29 | Endpoint público del callback, rate limit 20/min IP, respuesta genérica, página neutra | ADR-0012:117-124 · S:interfaces/http/public_endpoints.py:22-34 (retirado en M5; vuelve con M21 y **requiere revisar ADR-0011 §6**) | M21 | missing backend contract |
| 30 | URL pública de la instancia para construir `cb` | ADR-0012:109, :132 · S:platform/config.py (no hay ajuste de URL pública; grep `PUBLIC|BASE_URL` vacío) | M21 | missing backend contract |
| 31 | Auditoría de desvincular (sin identidad de Last.fm) | OQ:1469-1471 (D-105) · ADR-0012:123 · S:audit/entry.py:19 | M21 | clear |
| 32 | Borrado de usuario purga vínculo y `sk` | OQ:282 (D-24) · S:identity/user_deletion.py:99 («no hay Last.fm todavía») · regla `server.md`: nueva tabla → `TRUNCATE` en `test_owner_bootstrap.py` | M21 | clear |
| 33 | Logout del cliente invalida el estado Last.fm | C:state/session_controller.dart:762, :813 | M21 | clear (ya existe) |
| 34 | Panel de demo «Force Last.fm state» | C:features/settings/settings_screen.dart:552-570, state/ui_flags_controller.dart:24-104 | M21 | clear (retirar o dejar tras flag de demo, como en milestones previos) |
| 35 | Uso no comercial | OQ:505-507 (D-51) | — | clear (sin trabajo) |

---

## 2. Lo que ya existe y se reutiliza

**Cliente (mocks de M0, reutilizables tal cual salvo la fuente de datos):**
- Modelo `LastFmLinkState {notLinked, linking, linked, error}` y `LastFmStatus` (C:domain/lastfm.dart:6-73). Le faltaría un estado
  «no disponible en la instancia» si P5 lo pide.
- `LastFmController` con invalidación selectiva D-15 (C:state/lastfm_controller.dart:22-83). Hoy `startLinking()` + `completeLinking()`
  son síncronos y locales (C:lastfm_screen.dart:141-145, comentario «En M0 no se abre el navegador»).
- Pantalla, ruta y entradas de Perfil/Ajustes/Home (tabla #1-#4, #17). Hoja de confirmación de desvincular (C:lastfm_screen.dart:178-197).
- Invalidación al cerrar sesión (C:state/session_controller.dart:813).
- **No existe:** apertura del navegador del sistema (sin `url_launcher`), deep links, cliente HTTP de la integración, botón «Ya he autorizado»,
  enlace a «gestionar apps en Last.fm».

**Servidor:**
- Subclaves `k_instance_secrets` / `k_user_secrets` derivables (S:platform/keyring.py:93-94, :183). **Sin** cifrado AEAD de campos (:10-16).
- Hueco reservado del callback en la lista cerrada de públicos (S:interfaces/http/public_endpoints.py:22-34) y en la sesión
  (S:interfaces/http/session_enforcement.py:33); anuncio de capacidades preparado (S:interfaces/http/routes/server.py:53, `lastfm.callback`).
- SSE en marcha (S:realtime/hub.py:76-83): falta un tipo de evento de cuenta vinculada.
- Origen «Last.fm» ya previsto en matching para M22 (S:matching/models.py:84, migraciones 0011:110, 0014:10). No es de M21.
- **No existe:** tabla de vínculos pendientes `token_hash → user_id`, tabla de cuenta vinculada con `sk` cifrada, cliente firmado `api_sig`,
  configuración de `api_key`/`shared_secret`, URL pública.

---

## 3. Decisiones previas: qué toca a M21 y qué no

| Decisión | Aplica a M21 | Nota |
|---|---|---|
| D-42 (OQ:436) | **Sí, núcleo** | Flujo servidor + navegador + callback; secreto nunca al cliente; `sk` cifrada |
| D-15 (OQ:193) | **Sí** | Refresco reactivo al vincular/desvincular |
| D-17 (OQ:219) | Sí (parcial) | Deep link de retorno «desde el principio»; ver P4 |
| D-20 (OQ:239-246) | Sí | Ajustes → Cuentas vinculadas → Last.fm en las dos plataformas |
| D-24 / D-25 (OQ:273-290) | Sí | Purga al borrar usuario; callback es el único público nuevo |
| D-29 (OQ:317) | Sí | Credenciales de instancia separadas de las personales |
| D-50 / D-65 (OQ:501, 602) | Sí (pantalla Last.fm) | En mixes: M23 |
| D-51 (OQ:505) | Sin trabajo | |
| D-63 (OQ:588) | **Sí** | HTTPS estricto con fallo cerrado ya en getToken/getSession |
| D-66 (OQ:608) | **Sí** | Copias honestas de desvincular |
| D-67 (OQ:614) | Parcial | Solo tráfico interactivo P0 en M21 |
| D-105 (OQ:1469-1471) | Sí | Registro de auditoría de desvincular |
| D-14 (OQ:182) | Solo el aviso de Home | Recomendaciones reales: M23 |
| D-13, D-49, D-64 | No | M23 / M22-M23 |
| D-43, D-44, D-167 | No | M22 |
| D-287 (OQ:4511) | Marco | Abre M21 |

---

## 4. Observado / inferido / desconocido

- **Observado:** en ambos HTML vincular es un toggle instantáneo con toast (M:1505, D:1188); en escritorio no hay pantalla, solo fila;
  el usuario de ejemplo es `joel_rocks` (M:1494); el botón vinculado es rojo «Disconnect/Desconectar» (M:1501-1502); no hay estados de
  error, espera ni caducidad en ningún HTML.
- **Inferido:** el escritorio reutiliza la pantalla móvil (ya lo hace el cliente vía `desktop_router.dart:165`, por D-20); la fila de
  escritorio «Scrobble everything you play» (D:1188) debe seguir el mismo criterio de honestidad que P2.
- **Desconocido:** si Last.fm acepta `cb` distinto del registrado (spec:113, NO VERIFICADO; el diseño no depende de ello); cómo detectar
  una revocación hecha en Last.fm sin llamadas con `sk` (M22).

---

## 5. Preguntas de producto para el owner

Regla del proyecto: primero cómo lo hace Spotify / otras apps. Sin búsquedas web (otro agente investiga); lo que sigue sale de `docs/`
y de conocimiento general, **dicho como tal**: apps que vinculan Last.fm desde escritorio/móvil (p. ej. clientes de scrobbling)
suelen abrir el navegador y esperar a que el usuario vuelva, con un botón de «ya he autorizado»; el propio protocolo desktop de Last.fm
lo describe así (spec:114). Verificar con el agente de investigación.

**P1 · BLOQUEANTE (comportamiento + visual) — ¿Cómo se ve la espera mientras el navegador está abierto?**
El HTML no tiene diseño (tabla #6) y el owner exige fidelidad 1:1, así que cualquier diseño es propio.
- A) Estado dentro de la misma tarjeta (M:661): título «Esperando a Last.fm…», texto «Autoriza en el navegador y vuelve», botones
  «Ya he autorizado» (primario) y «Abrir Last.fm otra vez» + «Cancelar» (secundarios). Al caducar (60 min) vuelve a «Conectar».
- B) Hoja modal sobre la pantalla con los mismos elementos.
- C) Pantalla completa intermedia.
- **Recomendación: A.** No introduce componentes nuevos, encaja con la estética de la tarjeta, y deja visible que la espera no es un fallo
  (`ui-feedback.md` punto 4). La completitud llega sola por SSE/sondeo (ADR-0012:114, :129); el botón es la salida explícita.

**P2 · BLOQUEANTE (promesas en pantalla) — ¿Qué dicen las ventajas y el texto «vinculado» mientras M22/M23 no existan?**
El prototipo promete «Melora sends every play to your profile», «Automatic scrobbling», «Your loved tracks in sync», «Recommendations on Home»
y «Recently scrobbled» (M:1495-1503, D:1188), nada de lo cual será cierto al cerrar M21.
- A) Texto del prototipo tal cual.
- B) Ocultar las ventajas y «Recently scrobbled» hasta su hito; texto vinculado neutro («Conectado como X»).
- C) Mostrar las ventajas atenuadas con «Próximamente».
- **Recomendación: C** para las ventajas y **ocultar** «Recently scrobbled» (no hay datos; UI-Q46 sigue abierta). Mantiene la forma
  del prototipo sin prometer algo falso. Corolario: decidir el tercer perk — el HTML dice «loved in sync» (D-44 decidido),
  el cliente dice «Mixes made for you» (C:lastfm_screen.dart:113-117); recomiendo volver al del HTML.

**P3 · No bloqueante — Redacción de la atribución (D-65).**
`app_strings.dart:1189` dice «Music data and images from Last.fm», pero en M21 no se muestra ningún dato ni imagen de Last.fm.
- A) Ninguna atribución hasta que se muestren datos (M22).
- B) Crédito corto en la pantalla Last.fm: «Con la tecnología de Last.fm» + enlace al perfil del usuario (URL que da la API, D-65).
- **Recomendación: B** sin «images»; cumple D-50 «como mínimo en Ajustes → Cuentas vinculadas → Last.fm» sin afirmar lo que no ocurre.
  Pendiente de lo que traiga la re-verificación paralela.

**P4 · No bloqueante — ¿Deep link de retorno en M21?**
D-17 pide deep links «desde el principio» para Last.fm; ADR-0012:122 hace que el callback sea una página neutra y que el cliente se entere por
SSE/API. Un deep link exige esquema propio por plataforma y abre otra superficie de entrada.
- A) Sin deep link: la página del callback dice «Vuelve a Melora»; la app se actualiza por SSE al volver.
- B) Página del callback con botón «Abrir Melora» (`melora://…`) además de SSE.
- **Recomendación: A** en M21 (menos superficie; SSE ya existe), dejando B como mejora. Cambia D-17 en lo que respecta a Last.fm: si el
  owner lo acepta, anotarlo como decisión.

**P5 · No bloqueante para el owner, sí para el plan — Configuración de credenciales de instancia y estado «no disponible».**
- Producto: si el admin no ha configurado `api_key`/`shared_secret` (o Last.fm está caído / clave suspendida), ¿qué ve un Listener?
  A) Botón deshabilitado + «Last.fm no está disponible en este servidor; pídeselo a un administrador». B) Ocultar la entrada.
  **Recomendación: A** (honesto y explica el porqué; ocultarla deja a D-14 sin salida visible).
- Arquitectura (para el orquestador, no el owner): en M21, ¿variables de entorno como `SPOTIFY_*` (S:platform/config.py:1667-1720) o
  configuración cifrada en BD como pide ADR-0012:97? La UI de admin es M24b.

**P6 · No bloqueante — Una misma cuenta de Last.fm en dos usuarios de Melora; re-vincular con otra cuenta.**
- A) Permitido (cada usuario tiene su `sk`; la instancia comparte rate limit igualmente).
- B) Prohibido.
- **Recomendación: A**, sin efecto visible en M21; en M22 provocaría doble scrobble y conviene re-preguntar entonces.
  Re-vincular: obligar a desvincular antes (el botón vinculado solo ofrece «Desvincular»), como en el prototipo.

**P7 · No bloqueante — Confirmación al desvincular.** El HTML desvincula sin confirmar (M:1505); el cliente pide confirmación
(C:lastfm_screen.dart:178). Recomendación: mantener la confirmación con el texto de D-66 y el enlace a «Revocar acceso en Last.fm».

---

## 6. Pasos de proceso que M21 arrastra (no son preguntas)
- Revisión de ADR-0011 §6 para añadir el callback a la lista cerrada de públicos (S:interfaces/http/public_endpoints.py:3-5, :34).
- Primer consumidor de cifrado AEAD de campos (S:platform/keyring.py:10-16) y de la tabla de secretos: ADR-0006 §10 ya lo cubre; comprobar si
  hace falta ADR nuevo o basta con implementarlo.
- Nueva dependencia de cliente para abrir el navegador (`url_launcher` u otra): según `architecture.md`, valorar si requiere ADR.
- Nuevas tablas que referencian `app_user` → añadir al `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` (regla `server.md`).
