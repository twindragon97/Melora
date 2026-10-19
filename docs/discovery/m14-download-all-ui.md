# M14 · «Download all» — discovery de UI

Fecha: 2026-10-19. Fuentes: `Melora UI-UX Design/Melora App.dc.html` (M) y
`Melora UI-UX Design/Melora App Desktop.dc.html` (D). Leyenda: **O** observado,
**I** inferido, **?** desconocido. Clasificación: `clear` / `ambiguous` /
`missing backend contract` / `future (Mxx)`.

Plan (`docs/implementation-plan.md` L126-131): M14 = Download all y
`BulkDownloadRequest`; M15 = cola, fairness y **repriorización**; M16 = progreso
individual y **de lote** (polling); M19 = SSE.

## 0. Lo ya decidido (no se vuelve a preguntar)

| Fuente | Qué fija |
|---|---|
| `feature-matrix.md` L108-109 | CAP-058 (Download all, `ambiguous`), CAP-059 (Drag to reprioritise, `ambiguous`) |
| `open-questions.md` D-82 L802-852 | Un único mecanismo `TrackList → BulkDownloadRequest → relaciones por pista → DownloadJobs compartidos`; semántica por estado (§7), idempotencia, orden visible = orden relativo del lote (§8), bulks solapados (§9), sin tope artificial (§10), fairness (§11), progreso agregado y estados terminales (§13), cancelar lote (§14) |
| D-83 L854-875 | `DOWNLOADING` ajeno se enmascara como `NOT_AVAILABLE`; bulk entero aceptado aunque la cuota activa sea menor |
| D-35 L366-371 | Listener: pedir, cancelar y repriorizar **solo lo suyo**; pausar toda la cola / reordenar la cola global = admin |
| D-09 L126-130 | Confirmación al tocar **una** pista no disponible (no habla de lotes) |
| D-31 L332-338 | Importar de Spotify: «Descargar las que falten» activado por defecto (M20, mismo mecanismo) |
| D-210 L3826-3830 + `roadmap.md` L76-85 | Alcance: playlists, álbumes, Liked y álbumes de YouTube Music guardados; cada canción externa cuenta contra el **tope diario de descargas desde búsqueda** |
| D-214 L3854-3858 | Recuadro de estado en **toda** página de álbum de YouTube Music |
| D-116 L1712-1728 | El mock de lotes/reordenar/progreso del cliente (`downloads_controller.dart`) sigue siendo simulación hasta M14-M16 |
| `m10-saves-discovery.md` L67, L75, L194 | Liked: **sin** Play/Shuffle/Download all en ambos prototipos; descargar Liked en lote = future M14 |

## 1. Inventario

| # | Elemento | M (líneas) | D (líneas) | Texto exacto | Comportamiento | Clasificación |
|---|---|---|---|---|---|---|
| E1 | Botón Download all en hero de detalle | L342: icono `⤓`, `aria-label="Download all"`, 50x50 junto a Play y Shuffle | L438: botón con texto `t.downloadAll` | EN «Download all» (D L873); ES «Descargar todo» (D L900). M sin texto visible | **O**: en album/artist/playlist `onDownload: this.download('thunder')` (M L1168, L1177, L1185; D L1072, L1081, L1089), que abre el sheet/modal `matching` (M L1090; D L984). Es un atajo del prototipo, no un lote. **I**: D-82 §6-7 | `clear` en forma; semántica `clear` por D-82; `missing backend contract` (no hay ruta de lote; `supports_bulk_download: false`, `roadmap.md` L80) |
| E2 | Download all en Liked | Sin botón (`m10-saves` P12, M L429-457) | Sin botón (D L545-610) | — | **O**: no existe en prototipo. D-210 lo incluye | `ambiguous` (dónde se coloca) → Q5 |
| E3 | Download all en página de artista | L1177 (hero común) | L1081 | igual que E1 | **O**: existe en artista. Pero D-211 sustituyó la página de artista por la de YouTube Music; D-210 no menciona artistas | `ambiguous` → Q4 |
| E4 | Recuadro de estado agregado | L346-357, datos L1183 | L445-456, datos L1087 | «4 On your server» · «1 Downloading» · «1 Queued» (M L913 / D L880) | **O**: solo en `playlist` en ambos; contadores fijos (no derivados). Sin chips de Failed ni Needs your pick. **I**: = `TrackListDownloadSummary` (D-82 §5). D-214 lo extiende a álbumes | `clear` (ya pintado por el cliente, `m9-playlists-discovery.md` P2); chips de failed/needs_pick `ambiguous` → Q3 |
| E5 | Nota de prioridad | L355 ← L931 | L454 ← L886 | M: «Tracks download in the order you see them. Drag to reprioritise.» D: «Tracks download in the order shown. Drag a row to reprioritise the server queue.» ES D L913: «Se descargan en el orden que ves. Arrastra una fila para cambiar la prioridad en el servidor.» | **O**: solo texto; ninguna fila de detalle ni de Downloads tiene asa. Las únicas asas (`cursor:grab`) son de la cola de reproducción (M L799; D L730). **I**: orden visible = orden inicial del lote (D-82 §8) | `future (M15)` para arrastrar; **texto D a revisar**: «the server queue» contradice D-35 y D-82 §8 (el usuario no reordena la cola global). El de M es compatible → Q6 |
| E6 | Pantalla Downloads: agrupación | L305-315, datos L1453-1454 | L378-413, datos L1172-1173 | Cabeceras = etiquetas de estado («Downloading», «Queued», «Failed») + contador | **O**: agrupa **por estado**, no por lote. **No hay tarjetas de lote, ni «x of y», ni progreso por lote, ni nombre de la lista de origen** en ninguno de los dos | `clear` (por estado). Tarjetas de lote = invención, no prototipo → Q2 |
| E7 | Posición en cola | L1136: `'#' + pos` a la derecha de la fila QUEUED | L1064: `n` | `#1`, `#2`… | **O**: índice dentro del grupo QUEUED (L1160). **?** si es posición global, por usuario o por lote | `ambiguous`, `future (M15)` |
| E8 | Progreso por pista | L1135: `x MB / 10.4 MB · 3.2 MB/s · ETA ns`, `p%` | L394-398, L1038: barra + `x / 10.4 MB · p%` | — | **O**: individual. **I**: D-82 §12, Flutter no inventa valores | `future (M16)` |
| E9 | Tarjetas de métricas de Downloads | — (no existe) | L358-365, L1166-1170 | «Downloading», «Queued», «Speed» `3.2 MB/s`/«—», «Server free space» `812 GB` | **O**: solo D. **?** si «Speed»/«Server free space» se muestran a un Listener | `future (M16)`; espacio libre `ambiguous` (fuera de M14) |
| E10 | Pause all / Resume all | — | L353, L871, L1174-1175 | «Pause all» / «Resume all»; toast igual a la etiqueta | **O**: solo D, sin distinción de rol. D-35: pausar la cola entera es admin | `ambiguous`, fuera de M14 (no es de lote) |
| E11 | Clear finished | — | L354, L871, L1176 | «Clear finished»; toast «List cleared» | **O**: solo D; no hay grupo de terminadas que limpiar (solo DOWNLOADING/QUEUED/FAILED) | `ambiguous`; afecta a estados terminales del lote → Q7 |
| E12 | Cancelar | **No existe** en Downloads ni en detalle (`row()` M L1125-1141 sin `onCancel`; el ✕ de L807 es de la cola de reproducción) | ✕ por fila L407 → `cancel()` L993-1000 pone `UNAVAILABLE` | `aria-label="Cancel"` | **O**: solo cancelación **por pista** y solo en D. **No hay «cancelar lote»** en ninguno. D-82 §14 define la semántica sin UI | `missing backend contract` + sin diseño → Q1 |
| E13 | Retry | M L1137 | D L1040 | «Retry» | **O**: por pista en FAILED. D-82 §7: Download all **no** reintenta FAILED | `clear` |
| E14 | Needs your pick en lote | Estado `AWAITING` / «Needs your pick» existe (M L913, L1121) pero **no** hay grupo en Downloads (L1454) | **No existe** `AWAITING` en D (L880, L1015-1023) | «Needs your pick» | **O**: un lote que deja pistas en NEEDS_PICK no tiene dónde mostrarlas en Downloads. D-82 §13: no bloquean el resto | `ambiguous` → Q3 |
| E15 | Pistas ya en el servidor | Fila AVAILABLE muestra duración (M L1136) | sin chip (D L1018) | — | **O**: nada en prototipo. **Decidido**: D-82 §7 «available → no hacer nada» | `clear` |
| E16 | Confirmación antes del lote (nº de pistas, tamaño, tiempo, tope diario) | No existe | No existe | — | **O**: ningún diálogo. D-09 solo cubre una pista. **?** qué pasa si el lote supera el tope diario (D-210) | `ambiguous` → Q8 (bloqueante) |
| E17 | Toast tras Download all | Solo los de una pista: «Downloading · X» / «Queued · X» (M L1095; D L990) | idem | — | **O**: no hay toast de lote. **Desviación del cliente**: «Missing tracks added to your downloads» (`app_strings.dart` L1386-1388) sin origen en prototipo | `ambiguous` (texto propio, revisable) |
| E18 | Estado vacío de Downloads | L295-304; textos L926 | L367-376; L870 | «Nothing downloading» / «Search for a track that is not on your server and Melora will fetch it.» / «Find music» | **O**: vacío = sin DOWNLOADING/QUEUED/FAILED (M L1453; D L1173). No hay estado «lote terminado» | `clear`; «lote terminado» `ambiguous` → Q7 |
| E19 | Nota de servidor | L316-319; L927 | L415-418; L872 | «Downloads live on your server» / «Every device signed into music.melora.io plays them straight away. No re-downloading.» (D añade «, no local copies to manage») | Informativo | `clear` |
| E20 | Badge de descargas | — | L54, L1140, L1143 | `n · downloads` (activas + en cola) | **O**: solo D (barra superior y sidebar) | `clear`; `future (M16)` para tiempo real |

## 2. Diferencias móvil / escritorio relevantes para M14

- Download all: icono sin texto (M) vs botón «Download all» (D). Shuffle igual: icono vs texto.
- Cancelar por pista y Pause all / Clear finished / métricas: **solo D**.
- Estado «Needs your pick»: existe en M, **no existe en D**.
- Nota de prioridad: textos distintos; el de D promete reordenar «the server queue».

## 3. Preguntas para el owner (solo las reales)

**Q1 · Cancelar un «Download all»: dónde y cómo. — BLOQUEANTE (datos/comportamiento)**
Ningún prototipo tiene «cancelar lote»; D-82 §14 fija la semántica. Sin
agrupación por lote en Downloads no hay sitio natural.
Opciones: (a) en el detalle de la lista, el botón Download all pasa a «Cancel» mientras el lote tenga pendientes; (b) sólo cancelación por pista; (c) un grupo por lote en Downloads con «Cancel all». Recomendación: (a), y comprobar antes cómo lo resuelve Spotify (toggle de descarga de la lista) según `look-at-spotify-first.md`.

**Q2 · ¿Downloads agrupa por estado (prototipo) o por lote? — BLOQUEANTE (navegación/UI)**
El prototipo agrupa por estado y no tiene «x of y». El progreso de lote vive solo en el recuadro del detalle (E4). Opciones: (a) mantener por estado y el progreso agregado sólo en el detalle; (b) añadir tarjetas de lote (invención). Recomendación: (a), fiel al prototipo; el progreso de lote es M16.

**Q3 · Pistas del lote en Needs your pick (y Failed): dónde se ven. — BLOQUEANTE (comportamiento)**
Downloads no tiene grupo de Needs your pick (M) y escritorio no tiene el estado. El recuadro sólo muestra available/downloading/queued. Opciones: (a) chip «n Needs your pick» y «n Failed» en el recuadro + grupo en Downloads en ambos shells; (b) sólo en las filas de la lista. Recomendación: (a).

**Q4 · ¿Download all sigue en la página de artista? — BLOQUEANTE (alcance)**
Está en ambos prototipos (M L1177, D L1081) pero D-211 cambió la página de artista y D-210 no la incluye. Opciones: (a) no, fuera de M14; (b) sí, sobre «On your server»/top tracks. Recomendación: (a).

**Q5 · Liked: dónde va el botón. — no bloqueante**
D-210 lo incluye, el prototipo no tiene acciones de lista en Liked. Recomendación: mismo hero/acciones que playlist, como Spotify.

**Q6 · Texto de la nota de prioridad. — no bloqueante (M14), bloqueante para M15**
Recomendación: usar el de M («…Drag to reprioritise.») y ocultarlo hasta que exista arrastrar (M15); retirar «the server queue» de D.

**Q7 · ¿Qué se ve cuando un lote termina? — no bloqueante**
No hay estado de terminado ni grupo que «Clear finished» limpie. Recomendación: el recuadro desaparece cuando todo está disponible (el cliente ya lo oculta si `available == total`); sin grupo de terminadas en M14.

**Q8 · Confirmación y tope diario. — BLOQUEANTE (comportamiento/permisos)**
Ningún prototipo confirma. D-210 hace que cada canción externa cuente contra el tope diario. Si un lote de 200 supera el tope: (a) se acepta entero y lo que exceda espera al día siguiente (coherente con D-83 §4); (b) se rechaza con aviso; (c) diálogo previo «Download N missing tracks? M count toward today's limit». Recomendación: (c) sólo cuando el lote supere lo que queda del tope, y (a) como semántica; investigar antes si Spotify confirma (descarga offline de listas grandes).
