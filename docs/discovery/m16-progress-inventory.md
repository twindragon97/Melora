# M16 · Progreso individual y de lote — inventario de discovery

Fecha: 2026-10-28. Origen: D-270 (`open-questions.md` L4369-4373). Plan: `implementation-plan.md` L128 y ajustes 3 y 7
(L148, L153-158). Fuentes de verdad visual: `Melora UI-UX Design/Melora App.dc.html` (**M**),
`Melora App Desktop.dc.html` (**D**) y el componente `TrackRow.dc.html` (**TR**) que M importa en todas sus filas.

Leyenda: **O** observado · **I** inferido · **?** desconocido. Clasificación: `clear` · `ambiguous` ·
`missing backend contract`. **[BLOQ]** = la duda cambia datos, permisos, navegación o comportamiento.

> Aviso al orquestador: `implementation-plan.md:128` sigue diciendo «M16 … (por *polling*)». Tras D-222 (ajuste 7,
> L153-158) M16 se construye sobre SSE de M19 y el *polling* es sólo el modo degradado. La fila de la tabla está
> desactualizada.

## 1. Lo que dibujan los prototipos

### 1.1 Progreso por pista

| # | Elemento | M | D | O / I |
|---|---|---|---|---|
| P1 | Barra en la fila que descarga | TR L41-48: barra 4 px, fondo `rgba(255,255,255,.09)`, degradado `#2E7BFF→#8B3DFF→#FF2D87`, `transition:width .25s linear`; sólo si `isDown` | Filas de búsqueda/home L175-182, detalle L486-493: barra 4 px, degradado `#00C2FF→#8B3DFF→#FF2D87`; sólo si `isDown` | **O**. Ojo: el degradado empieza en colores distintos en M y D |
| P2 | Texto bajo la barra | M L1135: `x MB / 10.4 MB · 3.2 MB/s · ETA ns` (11 px, `#6F748F`) | D L1038: `x / 10.4 MB · p%` (10.5 px, `#7FB0FF`) | **O**. Formatos **distintos** a propósito: M lleva velocidad y ETA, D lleva porcentaje y no velocidad |
| P3 | Columna derecha de la fila | M L1136: `p%` si descarga, `#pos` si en cola, duración si disponible | D: el porcentaje va dentro de P2; columna de estado con chip (L1035: sin chip mientras descarga) | **O** |
| P4 | Fila de la pantalla Downloads (D) | — | D L386-409: rejilla `1fr 260px 150px 110px`; **la barra y `dlMeta` se pintan en todas las filas del grupo, sin `sc-if`** (también en cola y fallidas, a 0 %); barra 5 px | **O**. **I**: probablemente descuido del prototipo (una cola a «0.0 / 10.4 MB · 0%»). → Q6 |
| P5 | Fila de la pantalla Downloads (M) | M L311-313: la misma `TrackRow` (P1-P3) | — | **O** |
| P6 | Aviso al terminar | M L1071-1072: toast `«Available · <título>»` cuando una fila llega al 100 % | D L945-962: el tick **no** emite toast al terminar | **O**: sólo M |
| P7 | Pausa global | — | D L948, L957: con `paused` las barras se congelan y «Speed» pasa a «—» (L1169) | **O**: sólo D (y D-229 ya lo resolvió como «Pause my downloads») |

### 1.2 Progreso de lote

| # | Elemento | M | D | O / I |
|---|---|---|---|---|
| L1 | Recuadro de estado de la lista | M L346-357, datos L1183: chips «4 On your server · 1 Downloading · 1 Queued» + nota | D L445-456, datos L1087: igual, en fila | **O**: **sólo contadores**. **No hay barra de lote, ni «x of y», ni porcentaje, ni bytes, ni velocidad, ni ETA** en ninguno de los dos |
| L2 | Botón Download all mientras corre el lote | M L342: icono `⤓` fijo | D L438: texto fijo | **O**: el botón **no cambia** (sin anillo, sin «Downloading…») |
| L3 | Lote en la pantalla Downloads | M L305-315 | D L378-413 | **O**: se agrupa **por estado**, nunca por lote (ya fijado en M14 Q2) |
| L4 | Tarjetas de métricas | — | D L358-365, datos L1166-1170: «Downloading» n · «Queued» n · «Speed» `3.2 MB/s` o «—» · «Server free space» `812 GB` | **O**: sólo D. Son de **la cola visible**, no de un lote |
| L5 | Insignia de descargas | M L1203, L1406: número `liveJobs` (descargando + en cola) en la pestaña | D L1140 `n · downloads`, L1143 contador en la barra lateral | **O** |

**Conclusión de los prototipos (O):** el «progreso de lote» que dibuja el diseño son **los contadores del
recuadro de estado (L1)** y las **métricas de la pantalla Downloads (L4)**. Todo lo demás de M16 es progreso por pista.

## 2. Lo que ya existe (M13, M14, M15, M19, M27)

### 2.1 Servidor

| Pieza | Evidencia | Estado |
|---|---|---|
| `bytes_done`, `bytes_total`, `percent` (null si no hay total, D-37), `phase` | `progress_projection.py:33-42`; `routes/downloads.py:166-178` | **Real**, por fila de `/me/downloads` y por SSE |
| Cadencia 0,5 s / 1 % y en cada cambio de estado | D-224; ADR-0005 §11 nota L529 | **Real** (M19) |
| `speed_bps`, `eta_s` | `routes/downloads.py:143-147, 162-163, 175-176, 249-250, 343-344, 363-364`: **siempre `null`** | **Contrato sí, dato no** |
| yt-dlp ya da velocidad y ETA | `providers/audio_source.py:84-85`; `youtube_music_audio.py:250-251` | Se leen del proveedor… |
| …pero no viajan | `acquisition/progress_notifier.py:85-118` sólo lleva `bytes_done`, `bytes_total`, `phase` | **El salto que falta** |
| El delta SSE ya los trata como progreso | `realtime/downloads_delta.py:27` | Preparado |
| Resumen de la cola propia | `routes/downloads.py:316-321` (`download_summary_body`, por `row_state`); `view=summary` L633-636 | **Real** |
| Resumen de una lista | `interfaces/http/track_row.py:691-716` (`total, available, downloading, queued(+matching), needs_pick, failed, cancelled`) | **Real**, ADR-0005 §16.10 |
| Resumen de un lote | `acquisition/bulk_state.py:88` (`bulk_download_summary`) y estado derivado (`derive_bulk_state`); `bulk_reader.py:122` | **Real** (contadores; sin bytes) |
| Lotes en SSE | `realtime/hub.py:28-31, 206, 220`: los eventos llevan `summary` y `bulks` | **Real** (M19) |
| Agregado de bytes/velocidad/ETA de un lote o de la cola | — | **No existe** en ningún sitio |
| Espacio libre del servidor | Sólo comprobaciones internas en `media/artwork_*.py`, `media/derivatives.py`; ninguna ruta | **No existe** |

### 2.2 Cliente

| Pieza | Evidencia | Estado frente al prototipo |
|---|---|---|
| Barra por pista | `ui/download_progress_bar.dart`; usada en `ui/download_bar.dart:35`, `ui/track_table_row.dart:273`, `downloads_screen.dart:366`, `desktop_downloads_screen.dart:413` | **Pintada** (M14/D-224), indeterminada en la fase sin progreso (D-225, rebote D-242) |
| Texto bajo la barra | `ui/download_bar.dart:60-65` (tamaño · velocidad · ETA); `app_strings.dart:1539-1556` (escritorio) y L116-138 | Formatea velocidad y ETA **si llegan**; hoy nunca llegan, así que M se queda en «x MB / y MB» y D en tamaño o `%` |
| Parseo de `speed_bps`/`eta_s` | `data/api/downloads_responses.dart:119-120, 465-466` → `download_row_support.dart:120-121` | **Listo** |
| Recuadro de estado | `detail_scaffold.dart:618-669`, `detail_desktop.dart:527` | **Pintado**, con chips extra (needs pick, matching, failed, no disponibles) decididos en M14 |
| Métricas de Downloads (D) | `desktop_downloads_screen.dart:114-141`: Downloading, Queued(+matching), **Failed** | «Speed» y «Server free space» **ocultas** (cabecera L9-13; m14 spec L398, L507: «ocultas hasta M16») |
| Insignia | `mobile_shell.dart:72, 96`; `sync_fallback_policy.dart:147` | Pintada, del almacén en vivo |
| Toast al terminar (M L1072) | Ninguna cadena en `lib/` (grep «Available · / Downloaded ·») | **?** no encontrado → Q7 |

### 2.3 Lo que los documentos dejaron para M16

- `m13-download.md:78` — «pintarlos y agregarlos es M16» (el pintado por pista lo adelantó M14, D-224; plan L158).
- `m14-download-all.md:306, 363, 398, 507` y `m14-owner-test-package.md:118, 127` — **sin barra de progreso del lote en la
  cabecera**; tarjetas «Speed» y «Server free space» ocultas hasta M16.
- `m19-realtime.md:510` (fuera de M19) — «progreso agregado del lote en la cabecera (M16); `speed_bps`/`eta_s` reales».
- `m15-queue-discovery.md:34` — «barra, métricas de velocidad/espacio» = M16.
- `m14-download-all-ui.md` E8, E9, E20 — `future (M16)`.

## 3. Hueco: lo que M16 debe entregar todavía

| # | Pieza | Clasificación | Notas |
|---|---|---|---|
| G1 | `speed_bps` y `eta_s` reales por pista, por SSE y en `/me/downloads` | `missing backend contract` (el campo existe, el dato no) **[BLOQ]** | ADR-0005 §11 L538-541 manda **calcularlos en el servidor con deltas reales**; yt-dlp ya los da. Elegir fuente → Q1 |
| G2 | Velocidad y ETA visibles en la fila de M (P2) | `clear` una vez G1 | El cliente ya los formatea; verificar el texto exacto `3.2 MB/s · ETA 6s` contra M L1135 |
| G3 | Fila de D: `x / y MB · p%` (P2) | `clear` | Ya es lo que hace `app_strings.dart:1558+`. No unificar con M |
| G4 | Tarjeta «Speed» de D (L4) | `ambiguous` | Agregado de la cola propia. Opciones en Q3 |
| G5 | Tarjeta «Server free space» de D (L4) | `missing backend contract` + permisos **[BLOQ]** | Q4 |
| G6 | Progreso de lote = contadores (L1) | `clear` y **ya entregado** | Si el owner quiere más que el prototipo → Q2 **[BLOQ]** |
| G7 | Toast «Available · título» al terminar (P6, sólo M) | `ambiguous` | Q7; cuidado con un lote de 200 → 200 toasts |
| G8 | Barra en filas en cola/fallidas de Downloads D (P4) | `ambiguous` | Q6 |
| G9 | Degradado de la barra distinto en M (`#2E7BFF`) y D (`#00C2FF`) | `clear` (1:1) | Comprobar que el cliente respeta los dos |
| G10 | Plan desactualizado (L128) | `clear` | Corregir el título de M16 |

## 4. Spotify primero (`look-at-spotify-first.md`)

**No verificado en este encargo: el agente no tenía acceso web.** No se citan enlaces para no inventarlos.

- Lo que los prototipos **ya resuelven** (barra, texto, contadores) no necesita investigación: manda el HTML.
- Sólo queda abierto **si el control de la lista muestra progreso del lote** (anillo en el botón de descarga, «x de y»).
  Recuerdo, **sin fuente comprobada**: en Spotify el interruptor de descarga de una playlist muestra un indicador
  circular mientras descarga y las pistas pendientes un icono de espera. Hay que verificarlo en la ayuda oficial de
  Spotify («Listen offline», support.spotify.com) y separar lo que diga un foro.
- La analogía es débil: la descarga de Spotify es **offline al dispositivo**; la de Melora es **al servidor
  compartido** (M L292 «To your server»; nota L316-319). YouTube Music (subidas/descargas) sería la segunda referencia.
- Recomendación: encargarlo a `integration-researcher` **sólo si** el owner elige en Q2 algo distinto del prototipo.

## 5. Preguntas para el owner

**Q1 · De dónde salen la velocidad y la ETA. — BLOQUEANTE (datos)**
yt-dlp ya da ambas; ADR-0005 §11 dice que el servidor las calcula con deltas reales y que la ETA es `null` si no hay
tamaño total.
- (a) **Recomendada:** las calcula el servidor con los deltas de `bytes_done` (lo que dice el ADR; no depende del
  proveedor y vale para cualquier fuente futura), con ventana corta para que no salten.
- (b) Pasar las cifras de yt-dlp tal cual (más barato; acoplado a un proveedor, cambia el ADR).
- (c) yt-dlp cuando las dé, deltas como respaldo (dos fuentes, más casos de prueba).

**Q2 · ¿Qué es «progreso de lote»? — BLOQUEANTE (UI/contrato)**
Los prototipos sólo dibujan contadores (M L346-357, D L445-456) y no tocan el botón Download all.
- (a) **Recomendada:** fiel al prototipo; el progreso de lote son los contadores ya pintados, que M16 sólo verifica en
  vivo. M16 queda en G1-G9.
- (b) Añadir «x de y» o una barra al recuadro (invención; contadores bastan, sin servidor nuevo).
- (c) Barra por bytes del lote (invención; exige agregado nuevo en servidor y en SSE). Antes, investigar Spotify (§4).

**Q3 · Tarjeta «Speed» de escritorio. — no bloqueante**
- (a) **Recomendada:** suma de `speed_bps` de mis filas que descargan, calculada en el cliente (agrega datos del
  servidor, no inventa), «—» si no hay ninguna o estoy en pausa (D L1169).
- (b) Agregado servido por el servidor en `summary`.
- (c) Seguir oculta.
¿Y la tarjeta «Failed» que hoy ocupa su sitio? Recomendado: mantenerla como quinta tarjeta.

**Q4 · «Server free space». — BLOQUEANTE (permisos)**
No hay dato en el servidor; es información de la instancia.
- (a) **Recomendada:** sólo para quien administra (Owner/Admin); un Listener no la ve. Encaja mejor en M24b.
- (b) Para todos los usuarios, como en el prototipo.
- (c) Fuera de M16; sigue oculta.

**Q5 · Formatos distintos en móvil y escritorio. — no bloqueante**
M: `x MB / y MB · velocidad · ETA`; D: `x / y MB · p%`. Recomendado: mantenerlos distintos (1:1).

**Q6 · Filas en cola o fallidas en Downloads de escritorio. — no bloqueante**
El prototipo pinta barra a 0 % en todas (D L394-399 sin condición). Recomendado: barra sólo en las que descargan,
como en las demás pantallas; el hueco queda vacío.

**Q7 · Aviso al terminar una descarga. — no bloqueante**
M avisa «Available · título» (L1072); D no. Recomendado: en ambos shells un aviso por descarga suelta y **uno solo por
lote** al terminar el lote, para no soltar cientos de avisos (propuesta propia, a confirmar).
