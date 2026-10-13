# M17 — Streaming y reproducción mínima

> Estado: **plan**, escrito el 2026-10-12 tras cerrar el Discovery de alcance.
> Decisiones que lo fijan: **D-119** (el corte), **D-120** (T2 fuera), **D-70**
> (la pool es AAC/M4A), **D-70bis** (conversión en ingesta, no aquí).
> Depende de: ADR-0006 §9 (MediaTicket), ADR-0008 §3 y §5 (requisitos de
> cliente, endpoint y `Range`), ADR-0011 §7 (forma de la referencia).

## 1. Qué entra y qué no

**Entra:**

- `MediaTicket` con `res=audio`: emisión, verificación y ligadura a la sesión.
- `GET …/media/audio/{asset_id}`: `Range`, `206`, `416`, `HEAD`, `ETag` fuerte,
  `Accept-Ranges`, las cabeceras `X-Melora-*` y `Cache-Control: private`.
- Una referencia de audio en el contrato, para que el cliente sepa qué pedir.
- **Reproducción mínima en el cliente**: que una pista descargada **suene**,
  con el decoder real, en Android y en Windows. Sin UI de player.
- El **gate de códecs en dispositivo real**, que es lo que cierra M17.

**No entra, y está decidido, no olvidado:**

> El residuo que esto deja abierto (el formato real de la pool, D-70bis) está
> indexado en [`docs/improvements.md`](../improvements.md) §11.

| Fuera | Por qué | Dónde va |
|---|---|---|
| T2 (re-codificar), su caché, su ffmpeg | D-120: su único disparador vivo es la preferencia de D-72, que no existe en el código | Con D-72 |
| Reglas 3 y 4 de ADR-0008 §5.1 | Son las ramas de T2; quedan inalcanzables | Con D-72 |
| **R-C4** (capacidades declaradas en la sesión) | Existe para alimentar la decisión de §5.1, y sin T2 la regla 1 gana siempre. Implementarlo ahora es una columna nueva en `session` que **nada lee** | Con D-72 |
| Cola, seek de usuario, miniplayer, controles de sistema, buffering, resume | D-119 los redefine como la *experiencia* | M18 |
| Elección de calidad | Es D-72 | Con D-72 |
| HLS/DASH | ADR-0008 §5.2 lo descarta para v1 con motivo | — |

**Residuo que R-C4 deja abierto, y conviene que no se pierda:** si alguien
cambiara `acquisition.preferred_source_format` más adelante, §4.4.1 dice que la
pool **no** se reescribe, así que podría volverse mixta — y sin R-C4 nada
detectaría una incompatibilidad. Hoy no es un riesgo real, y por un motivo más
bruto que el ajuste: **la pool está vacía** (se limpió para las pruebas de M13)
y **el ajuste todavía no existe en el código** — ADR-0008 fija `aac` como valor
de fábrica, pero lo que el worker pide hoy es `bestaudio` a secas (medido el
2026-10-12, y es trabajo pendiente anotado en D-70bis). Mientras siga así, el
formato de la pool lo decide lo que ofrezca la fuente, no una configuración que
alguien pueda cambiar. La condición a revisar nace el día que ese ajuste exista
de verdad.

## 2. Trabajo previo: cerrar dos costuras del contrato — **HECHO (2026-10-12)**

Esto va **antes** de escribir código, porque es precisamente el defecto que
costó M13 (el prefijo `/api/v1` ausente en tres rutas de
`downloads_repository.dart`).

- **C1 · La ruta y el nombre del parámetro no coinciden entre ADR.**
  ADR-0008 §5.2 escribe `GET /media/audio/{asset_id}?prf={perfil}&t={ticket}`;
  ADR-0011 §7 escribe `GET /api/v1/media/audio/{asset_id}` y su ejemplo de
  artwork usa `?ticket=`. Hay que **elegir una grafía** y corregir el ADR que
  no la use. ADR-0011 es el contrato, así que manda él: prefijo `/api/v1` y
  `?ticket=`.
- **C2 · La forma de la referencia de audio no está especificada.** ADR-0011
  §7 muestra la de artwork y para audio sólo da la ruta; su cierre dice que
  «aquí sólo se fija la forma de la referencia», y no la fija. Hay que decidir
  si cada fila disponible lleva `audio: {asset_id, …}` o si el cliente obtiene
  la referencia aparte. Criterio: el propio ADR ya avisa de que
  `TrackListItem` engorda, y emitir un ticket de 6 h por fila en una lista de
  200 pistas firma 199 tickets que nadie usará. Apunta a llevar `asset_id` en
  la fila y emitir el ticket por `POST /api/v1/media/tickets` al ir a
  reproducir.

Las dos se resolvieron con una anotación en los ADR, no con código: ADR-0008
§5.2 lleva ya la grafía única (`/api/v1` y `?ticket=`), y ADR-0011 tiene un
**§7.1** nuevo que fija la forma: la fila lleva `audio: {asset_id}` o `null`, y
el ticket se emite al reproducir.

## 3. Piezas, una por encargo

El reparto respeta `agent-boundaries.md`: una pieza por encargo, informe como
primera obligación, y los agentes de código **en secuencia** mientras los
worktrees sigan rotos en esta máquina.

| # | Pieza | Agente | Notas |
|---|---|---|---|
| ~~P0~~ | ~~Cerrar C1 y C2 en los ADR~~ | yo (Opus) | **Hecho el 2026-10-12**: ADR-0008 §5.2 corregido, ADR-0011 §7.1 fijada |
| P1 | `MediaTicket` `res=audio`: emitir, verificar, ligar a `sid`, TTL 6 h + **pruebas unitarias** | `server-engineer` | **Aquí se paró el 2026-10-12.** El encargo se lanzó y se detuvo a petición del owner antes de que escribiera nada; el árbol quedó limpio. Hay que relanzarlo entero. `k_media` **ya existe** en `platform/keyring.py:95`; no hay que derivar nada nuevo |
| P2 | `POST /api/v1/media/tickets` y la referencia de audio en la fila | `server-engineer` | Depende de P0 y P1 |
| P3 | El endpoint de bytes: `Range`, `206`, `416`, `HEAD`, `ETag`, `X-Melora-*` + **pruebas unitarias** | `server-engineer` | La tabla de ADR-0008 §5.2 es la especificación, literal |
| P4 | Pruebas de **integración**: seek real, rango no satisfacible, ticket caducado, ticket de otro usuario, ticket de otro asset, cierre de sesión cortando la reproducción | `test-verifier` | Pieza aparte por regla medida: sembrar la BD cuesta media docena de turnos |
| ~~P4b~~ | ~~`acquisition.preferred_source_format` y rebajar los dos assets Opus~~ | `server-engineer` + yo | **Hecha el 2026-10-12.** La pool es ahora `aac`/`m4a` a 129,4 k, sin avisos de incumplimiento en el worker. Verificado contra la pila real: `HEAD` da 200 con `audio/mp4` y las cabeceras `X-Melora-*` medidas, y `bytes=100-199` da 206 con su `Content-Range` |
| ~~P5~~ | ~~Spike de motor de audio medido~~ | `flutter-client-engineer` | **Hecho el 2026-10-12.** Las dos rutas medidas en las dos plataformas; informe en ADR-0018 §3 |
| ~~P6~~ | ~~ADR del motor elegido~~ | yo (Opus) | **Hecho el 2026-10-12**: ADR-0018. media_kit en Windows, ExoPlayer en Android. Licencia del binario medida: LGPL |
| ~~P7~~ | ~~Camino de reproducción mínima en el cliente~~ | `flutter-client-engineer` | **Hecha el 2026-10-12.** 733 pruebas, analyze limpio. Incluye el límite de tiempo de ADR-0018 §6.1 |
| ~~P8~~ | ~~Revisión y auditoría de seguridad~~ | `code-reviewer`, `security-auditor` | **Hecha el 2026-10-12.** Revisión: un defecto (`Range` gigante → 500), arreglado. Auditoría: PASS, con H1 estructural arreglado y tres nits cerrados |

## 4. El motor de audio se elige midiendo, no leyendo

ADR-0008 §3 **no elige** el plugin y exige que lo confirme
`flutter-client-engineer` con pruebas en dispositivo. Buscado el 2026-10-12:
**ninguna fuente verifica AAC/M4A por `Range` en Windows** para ninguno de los
candidatos. Así que se mide.

Lo que D-70 cambia, y es lo que hace esto una decisión abierta otra vez: §3
marcaba «**no** Media Foundation a secas» y ese veto venía de **Opus/WebM**,
que es lo que aporta el paquete opcional Web Media Extensions (el «riesgo más
alto de este ADR», §2.2). Con la pool en **AAC-LC**, Media Foundation lo
decodifica nativamente y el veto pierde su motivo.

Dos rutas a medir, no a razonar:

1. `just_audio` + `just_audio_media_kit` — decodificadores **propios**
   (libmpv/ffmpeg): no depende de componentes opcionales del sistema, a cambio
   de binario más grande.
2. `just_audio` + un backend de **Media Foundation / WinRT** — más ligero,
   depende de los códecs del sistema, que para AAC-LC **son nativos**.

**Criterio de aceptación del spike**, y sólo esto: reproducir un M4A/AAC-LC de
la pool servido por nuestro endpoint, por HTTP con `Range`, en Windows y en
Android, y comprobar **R-C2** (seek por byte-offset) y **R-C3** (reintento de
rango tras corte de red sin reiniciar la pista). **R-C1 se reduce**: con la
pool uniforme, ya no hace falta exigir Opus en WebM, y eso **amplía** los
motores viables. Hay que anotarlo en el ADR.

> **Corregido el 2026-10-12.** Esta sección decía que la pool estaba vacía «así
> que no hay legado que lo obligue». **Medido: no lo estaba.** Sus dos assets
> eran **Opus/WebM**, descargados en la prueba manual de M13 antes de que el
> owner fijara AAC, y seguían siendo Opus porque
> `acquisition.preferred_source_format` no existía en el código: el worker
> pedía `bestaudio` y se quedaba con lo que diera la fuente.
>
> O sea que la pool ya estaba **mixta**, y medir el motor sobre ella habría
> medido el formato equivocado — y habría resucitado el veto a Media Foundation
> justo por el caso que D-70 quería eliminar.
>
> **Decisión del owner (2026-10-12):** implementar el ajuste con `aac` de
> fábrica (pieza **P4b**), borrar esos dos assets y volver a descargarlos ya en
> AAC/M4A. Así el gate de códecs se mide sobre el formato que la pool va a
> tener de verdad, no sobre dos restos.
>
> La lección, que es la de siempre en este proyecto: la frase estaba escrita
> como un hecho y era una suposición de hace un día.

## 5. Lo que cierra M17

- El **gate de códecs en dispositivo real** (`implementation-plan.md:419`),
  cumplible por fin gracias a D-119.

  > **Mitad cumplida el 2026-10-12.** El owner confirma que **suena en
  > Android**: *«perfecto ya suena»*. Eso es la única comprobación de M17 que
  > ninguna prueba automática podía dar, y viene de sus oídos, no de una
  > medición mía.
  >
  > **Falta Windows.** D-07 fija las dos plataformas como oficiales, así que el
  > gate no está cerrado con una. La app está compilada y corriendo allí.
  >
  > Confirmó también, sin que fuera un defecto, las dos ausencias que el
  > paquete de prueba le avisaba: **la pausa no corta el audio y no se puede
  > mover la barra de progreso**. Las dos son M18 por D-119. Que las note es
  > señal de que el corte de M17 se siente estrecho desde dentro — conviene
  > tenerlo en cuenta al planificar M18, no como defecto sino como prioridad.
- Paquete de prueba del owner con comportamiento **audible**, no cabeceras
  HTTP: ése fue el motivo del corte.
- Revisión y auditoría de seguridad: el endpoint sirve bytes autorizados y el
  ticket viaja en la URL, así que entra de lleno en `security.md`.
