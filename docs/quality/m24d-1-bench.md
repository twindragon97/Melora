# M24d-1 · Recorrido del banco en el emulador (2026-11-15)

Recorrido de los criterios de `docs/specifications/m24d-merge.md` §5.2 (1-11; el 12 es de M24d-2 y queda fuera).
Lo hice yo, no un agente. **Nada de esto es el paquete de prueba del owner**: es la comprobación previa que la
regla de `milestone-gates.md` exige antes de pedirle nada.

## Montaje

- **`api` temporal en el 8001** contra `melora_ci`, con imagen propia (`melora-api:m24d1`), volúmenes propios y un
  Owner de prueba. **La pila del owner no se toca**: `melora` sigue en `0069` y no se le aplican 0070-0072 hasta
  cerrar M24d. El compose vive en el scratchpad, no en el repositorio.
- `melora_ci` vaciada antes de sembrar (identidad, datos de usuario y catálogo en **una** sentencia: las tablas de
  usuario referencian `track`, así que truncar el catálogo aparte da `cannot truncate a table referenced in a
  foreign key`).
- Tres cuentas creadas por la API real: el Owner de prueba por bootstrap, y dos oyentes por invitación + alta.
- Catálogo sembrado: un artista compartido y, bajo él, una pareja con audio en una sola («Hysteria»), una pareja
  sin audio en ninguna («Stargazer») y un **trío** con audio en las tres («Painkiller»).

**Por qué el trío, que no estaba en el plan:** medido, **una pista sin audio no se puede dar de alta en la
biblioteca** — el like responde `404 library.track_not_found`, y `TRACK_ADDABLE_TO_PLAYLIST_SQL` lo confirma
(exige audio en el servidor, o estar ya en una playlist, escucha o like del propio usuario). Así que el escenario
4, que pide que un usuario dé like a **las dos** pistas, no cabe en una pareja asimétrica. El trío da además el
tercer elemento que necesita el escenario 9.

**Audio real.** El almacén es por sha256 bajo `/data/media/audio/<2>/<2>/<sha>.m4a`, así que un `storage_ref`
inventado no suena. Copié un fichero real al volumen del banco y apunté los assets a él. Sin esto, los escenarios
5 y 6 solo se podrían afirmar leyendo la base.

## Resultado por criterio

| # | Criterio | Resultado |
|---|---|---|
| 1 | Sembrar las parejas | **Hecho**, con el trío añadido por el motivo de arriba. |
| 2 | Las parejas salen con «Same title · same artist · Δ 0:00»; el oyente da 403 | **PASA.** Cinco parejas en pantalla, sin ningún dato de cuentas. El `GET /admin/catalog/duplicates` con el token de un oyente da **403**. |
| 3 | La que tiene audio lo dice y viene preseleccionada | **PASA.** «Audio available» frente a «No audio», y la que tiene audio viene marcada. En el trío, con las dos iguales, gana **la más antigua**, que es el desempate de §5.3. |
| 4 | Merge con datos de dos usuarios | **PASA, medido en base.** Un solo like en la superviviente **con la fecha más antigua de las dos**; los dos ítems de playlist movidos con sus posiciones 0 y 1; la absorbida con `merged_into_id`. |
| 5 | El audio pasa a la que no lo tenía | **PASA, y suena.** `audio_outcome = take_absorbed`, la absorbida se queda con 0 principales y la superviviente con 1. En el emulador la superviviente **reproduce**: la barra de progreso avanzó de 101 a 182 a 222 px en tres capturas. |
| 6 | Un cliente con el id viejo acaba en la superviviente | **PASA por la ruta.** Un `PUT` de like con el id **viejo** cayó en la superviviente. **No pude montar el caso tal como lo describe la spec** («la app abierta en una cola que contiene A»): la cola no sobrevive a un arranque en frío, y sin arranque en frío el reproductor reanuda el flujo ya abierto sin volver a resolver. |
| 7 | Un job en curso se cancela, y la confirmación lo avisa | **PASA.** La confirmación añade un punto ámbar «The download of … will be cancelled» y cambia el punto 3 a «A cancelled download is not restarted…». En base: `download_cancelled = true` y un `merge_cancel_requested` en `job_event`. **Matiz:** el banco no lleva worker, así que la cancelación queda **pedida** y no completada; eso es lo esperado sin worker, no un defecto. |
| 8 | Deshacer devuelve las tablas a como estaban | **PASA, y es exacto.** Los dos likes vuelven a sus pistas **con sus fechas originales**, los dos ítems vuelven con sus posiciones, y el like que un oyente hizo **después** del merge **se conserva** — que es justo lo que promete la confirmación. El par vuelve a la lista. |
| 9 | Deshacer bloqueado por una fusión posterior | **PASA.** La fusión anterior cambia el botón por «Undo the later merge into «…» first». **Con un defecto detrás**, abajo. |
| 10 | «Not a duplicate» quita el par y el aviso lo devuelve | **A MEDIAS.** El par se va y no vuelve al refrescar, correcto. **El aviso con «Undo» no aparece nunca**, así que la segunda mitad del criterio no se cumple. Defecto abajo. |
| 11 | Las acciones salen en la auditoría sin usuarios ni recuentos | **PASA.** `catalog.track.merged`, `catalog.track.merge_undone`, `catalog.duplicate.dismissed` y `catalog.duplicate.undismissed`, con actor y hora, y el objetivo como **tipo** («track», «catalog_merge»). Ni nombres de oyentes ni cifras. |

## Defectos encontrados

1. **«Not a duplicate» no se puede deshacer desde la aplicación (medio).** El aviso con «Undo» no llega a
   pintarse, ni desde el menú «…» de la fila ni desde el botón de la pantalla Compare. Comprobado con tres
   fotogramas seguidos en menos de un segundo y de nuevo a 1 s y 3 s, con una ventana de 5 s. El estado
   (`dismiss` pone `undoable`), la vista (`if (state.undoable != null) _UndoToast`), el método del repositorio y
   la ruta del servidor (`undismiss`, 204 medido) **existen todos**; lo que falla es que el aviso no se pinta.
   Un toque por error esconde la pareja sin camino de vuelta en la interfaz.

   **Aviso para quien lo arregle:** el aviso de la fusión es **otro** camino (`leaveAfterMerge` no llama a
   `_showUndo`), así que verlo funcionar no demuestra nada sobre éste. Yo me confundí con eso al principio.

2. **La fila bloqueada por un «later merge» no se reevalúa (bajo).** Al deshacer la fusión posterior desde la
   misma pantalla, la fila anterior **sigue mostrando** el mensaje ámbar de bloqueo; esperé 12 s y no cambió.
   Saliendo y volviendo aparece su «Undo merge». El estado de unas filas depende de otras y nadie las vuelve a
   pedir.

## Anotado, no defecto

- **«Different version tags.» con VERSION idéntica en las dos columnas.** El aviso es correcto —mis pistas de
  banco llevan `variant_key` aleatorios—, pero el texto habla de «version tags» justo encima de un campo
  **VERSION** que dice «Original» en las dos, y eso se lee como una contradicción. Con datos reales dos pistas del
  mismo título compartirían `variant_key` y el aviso no saldría, así que **no lo he visto con datos realistas**;
  queda dicho como riesgo de redacción, no como defecto medido.
- La tarjeta de Compare no indica que una de las dos tiene una descarga en curso; el aviso aparece solo al
  confirmar. No lo pide ningún criterio.

## Segunda vuelta: los dos defectos arreglados y vueltos a medir (mismo día)

Arreglados en `13c7eda1` y **comprobados otra vez por mí en el emulador**, con APK nuevo.

- **Causa real del defecto 1, que no era ninguna de mis tres sospechas.** El aviso **sí** se pintaba y el estado
  era correcto: estaba en `Positioned(bottom: 26)` y el shell dibuja **encima** su barra de navegación (74 px más
  el inset) y el mini-player, así que quedaba tapado. Pasa a la misma altura que los toasts del shell (158 más el
  inset). Las pruebas no lo veían porque montaban la vista **sola**, sin barra encima; la nueva la monta con ella.
  Medido ahora: el aviso «Marked as not a duplicate · Undo» sale sobre la barra, con su barra de 5 s, y al
  pulsarlo **el par vuelve a la lista y el descarte desaparece de la base** (de 1 a 0).
- **Defecto 2**: tras deshacer la posterior, la fila anterior pasa de la nota ámbar a «Undo merge» **sin salir de
  la pantalla**, y la fila recién deshecha conserva su marca verde y su «The pair is back in Duplicates.» sin
  parpadear.

**Un aviso para quien repita esto:** la ventana del aviso es de **5 segundos**. En mi primer intento el toque de
«Undo» llegó tarde y pareció que no funcionaba; encadenando el descarte y el toque en la misma orden sí llega. No
confundir «el aviso expiró» con «el aviso no funciona».

## Tercera vuelta: el recorrido sobre la **instancia real** del owner (2026-11-15)

Decisión del owner: el paquete de prueba lo recorro yo en el emulador, **contra su servidor real**. Eso implicó
rehornear `api` y `worker` juntos y aplicar **0069 → 0072** a la base `melora`, que hasta hoy no las tenía.
Imágenes anteriores guardadas como `melora-api:pre-m24d1` y `melora-worker:pre-m24d1`. Migración limpia, `api`
sana, worker sin reinicios y el turno de Last.fm girando con normalidad.

**Sus dos duplicados reales**, los mismos que el inventario §7 anticipaba: *Lay All Your Love On Me* (Avantasia) y
*Pour Some Sugar On Me* (Def Leppard), los dos con Δ 0:00. Antes de tocar nada: ningún like, ninguna playlist y
ninguna escucha sobre las cuatro pistas, y de Avantasia solo una copia con audio.

### Lo que la ficha enseña con datos reales y no se veía en el banco

La pantalla de comparación muestra **el vídeo de origen de cada copia** —`yRaiODIhr5A` frente a `49zj4fUVIQc`—,
que es exactamente lo que las duplicó (ADR-0020 §2, D-206). Y **no** aparece el aviso «Different version tags»:
confirma que ese aviso era un artefacto de los `variant_key` aleatorios del banco y no sale con datos reales.

### Medido en su instancia

| Qué | Resultado |
|---|---|
| Lista | «2 possible duplicates», con sus carátulas reales. |
| Comparar | Preselecciona la copia **con audio**; la otra dice «No audio». |
| Fusionar la que tiene audio dentro de la que no | `audio_outcome = take_absorbed`; la superviviente pasa de 0 a 1 asset principal y la absorbida a 0. **Un «me gusta» que puse antes en la copia con audio se movió solo** a la superviviente. |
| Reproducir | La superviviente, que **antes no tenía audio**, reproduce su fichero real: barra de progreso medida avanzando. |
| Buscar | Sale **una sola** entrada, con el corazón relleno. |
| Deshacer | Restauración **exacta**: las dos copias vivas, el audio de vuelta en la original, el like donde estaba y el diario vacío. |
| «Not a duplicate» + «Undo» | El par se va y el aviso lo devuelve, **por encima del mini-player**. |
| Auditoría | `catalog.track.merged`, `catalog.track.merge_undone`, `catalog.duplicate.dismissed` y `.undismissed`, como `joel`, con hora y tipo de objetivo. |

**Estado final de su instancia:** 0 descartes, 0 fusiones vivas, 0 filas de diario, 0 pistas fusionadas, y el like
de prueba retirado. Su biblioteca quedó **exactamente** como la encontré; lo único que queda es el rastro de
auditoría, que es lo que debe quedar.
