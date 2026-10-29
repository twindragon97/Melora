# M20 · Revisión y auditoría (importar de Spotify)

Especificación `docs/specifications/m20-spotify-import.md` (D-280..D-285, §9 con las decisiones posteriores).

## Primera ronda: importación de playlist (`0d1e5a97..5c927a04`)

**Servidor (code-reviewer): PASS**, tres menores y nueve notas. Sin red dentro de transacciones; claves 5, 7 y 12
coherentes; `revision` correcta; carreras runner/elección resueltas por estado; aislamiento por usuario en la propia
sentencia. **No revisó las pruebas.**

**Cliente (code-reviewer): FAIL**, un bloqueante y seis menores.

**Auditoría (security-auditor): PASS**, cuatro bajos. SSRF cerrado (URL validada con `fullmatch`, peticiones
construidas desde el id, sin redirecciones, topes en streaming); token sólo en memoria con `__repr__` ofuscado;
aislamiento multiusuario correcto; 0042/0043 con mínimo privilegio; topes [DM-10] aplicados; sin registros sensibles.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| C-B1 | cliente | `RemovedDownloadRow` ignora `resolution_id`: el `removed` de un pick de importación no casa con su fila y queda fantasma en Descargas (§9.6) | **Arreglar** (CF1) |
| C-M1 | cliente | `ImportSync._recover` sólo añade: una importación que terminó durante un corte deja la tarjeta colgada y sin aviso | **Arreglar** (CF2) |
| C-M2 | cliente | «Continue in background» con el canal caído no pasa la importación a `ImportSync` | **Arreglar** (CF2) |
| C-M6 | cliente | `ImportSync` no comprueba el usuario de la respuesta tras un `await` (posible fuga entre sesiones) | **Arreglar** (CF2); a re-auditar |
| C-M3 | cliente | Mover con filas sin pista: el optimista usa el índice de todas las filas sobre la lista de sólo pistas y la fila salta | **Arreglar** (CF3) |
| C-M4 | cliente | Quitar una «Not found» no responde al instante (`copyWith` sin `unresolvedItems`) | **Arreglar** (CF3) |
| C-M5 | cliente | Falta el anuncio «found» y la transición al resolverse una fila (§4.4) | **Arreglar** (CF4) |
| C-N2 | cliente | Un `state` desconocido tumba la respuesta y, al quinto sondeo, dice «connection lost» | **Arreglar** (CF1) |
| C-N3 | cliente | `spotify_import.daily_limit` cae a «too many requests» | **Arreglar** (CF1) |
| C-N1 | cliente | La marca de origen copia el enlace; «Needs your pick» abre la playlist sin filtrar | Decidido: D-285 (copia) y sin filtro en M20 (§4.4 no lo pide); a `improvements.md` |
| S-M1 | servidor | Una excepción no prevista en una resolución corta el turno de todos y se repite | **Arreglar** (SF1) |
| A-B1 | auditoría | Una importación puede quedar en `reading` (`DecodingError`, `RecursionError`) | **Arreglar** (SF1) |
| A-B2 / S-N4 | ambos | `run_reading` sin plazo total para la resolución de todos | **Arreglar** (SF1) |
| S-M2 | servidor | El primer turno de cada réplica marca `interrupted` lecturas recién creadas | **Arreglar** (SF1, umbral) |
| S-N5 | servidor | Relojes de aplicación y de base mezclados en el runner | Arreglar en SF1 si es local |
| S-M3 | servidor | Descartar un pick de importación no emite `playlist_import.changed` | **Arreglar** (SF2) |
| S-N1 / S-N3 | servidor | Rama «reutilizado» sin comprobar quién ganó; reutilización de mapeos sin filtrar estado | **Arreglar** (SF2, defensivo) |
| S-N2 | servidor | Tope diario capturado dentro del `begin()` en `resolve_queued` | **Arreglar** (SF2) |
| A-B4 | auditoría | El script de grabaciones no quitaba el autor visible (`authors`) | **Arreglado** (`25bac47a`) |
| A-B3 | auditoría | Sin tope global de vistas previas hacia Spotify (misma IP para todos) | Aceptado para uso privado (D-281.1); a `improvements.md` |
| S-N6..N9 | servidor | Nombre de constante invertido, métricas de lectura, lote no creado sin log, carátulas huérfanas | A `improvements.md` |

## Segunda ronda: arreglos, álbum y canción (`5c927a04..9fbae43f` servidor, `..8dfca363` cliente)

**Cliente (code-reviewer): FAIL**, un bloqueante; los arreglos CF1-CF5 verificados uno a uno.
**Servidor (code-reviewer): FAIL**, un bloqueante; SF1, SF2 y SF3 verificados.

| Id | Origen | Hallazgo | Decisión |
|---|---|---|---|
| C2-B1 | cliente | `ImportController.build()` no sube `_generation`: Riverpod 3 conserva la instancia al cambiar de sesión y el usuario B heredaría el enlace de A (y un «Saved to your library» falso si `_write` descarta) | **Arreglar** (CF6) |
| C2-M1 | cliente | Quitar una fila sin pista no baja «N pending» al instante | **Arreglar** (CF6) |
| C2-M2 | cliente | CF5 elige «no pedir descarga» por campos ausentes, no por el origen de la fila | **Arreglar** (CF6) |
| C2-N1 | cliente | `ImportSync._isSameUser` no compara `_epoch` (mismo usuario que sale y vuelve) | **Arreglar** (CF6) |
| S2-B1 | servidor | `/track` y `/album` sin limitador por usuario: cada llamada va a Spotify y a YouTube Music (repite el F2 de M12) | **Arreglar** (SF5) |
| S2-M1 | servidor | El guardado de álbum duplica el del `PUT` de D-257 y ya divergió (sin `write_rate_limiter`) | **Arreglar** (SF4) |
| S2-M2 | servidor | `resolve_queued` dentro de la petición de `/track` sin plazo total | **Arreglar** (SF5) |
| S2-M3 | servidor | La regla de confianza del álbum no es exactamente `_pick_album` (más estricta) | **Arreglar** (SF5: comentario y prueba que fije las dos) |
| S2-N8 | servidor | ¿Purga los expedientes del enlace de canción, que no tienen `playlist_import`? | **Verificar** (SF5) |
| S2-N1 | servidor | Un enlace de canción que reutiliza un expediente abierto de una importación con descarga dispara esa descarga | Aceptado: es la intención de la importación; anotado en spec §9 |
| S2-N2 | servidor | «open sin llamar al proveedor» revela que alguien ya resolvió esa pista | A la auditoría |
| C2-N2/N3, S2-N5/N7 | ambos | `unknown` sondea sin fin ante un estado terminal futuro; reapertura de la hoja; interrupción por `created_at`; `/track` lee el embed antes de mirar el pick propio | A `improvements.md` |

## Tercera ronda

- **Cliente, re-revisión de CF6: FAIL** ⇒ C3-B1: CF6 cambió el discriminador de la hoja de Descargas a `jobId`, pero una
  fila con `resolution_id` nunca trae `job_id` en el contrato: el pick de M12 dejó de descargar y la prueba era vacua
  (filas con una forma que el servidor no emite). **Arreglado** en CF7 (`acbd3d77`): vuelta a pista + variante, prueba
  con `fromJson` y las formas reales. Lección guardada: las pruebas de cliente se construyen con la forma literal del
  contrato.
- **Servidor, re-revisión de SF4/SF5: PASS.** Limitador antes de cualquier red en las tres rutas; el `PUT` sin cambio de
  comportamiento; `wait_for` coherente con la transacción. Menores: el cliente corta a 8 s y el servidor puede tardar
  hasta ~65 s en `/track` ⇒ **CF8**; una aserción que no puede fallar y dos *nits* ⇒ **SF6**.
- **Auditoría, segunda ronda (`5c927a04..bde1b5ef`): PASS.** Sin vulnerabilidades. H1 (oráculo de existencia agregado en
  `/track`) aceptado y documentado en spec §9.9; H2 (descarga por expediente compartido) aceptado y con re-comprobación
  del permiso en SF6 (spec §9.10); H3 (plaza del tope diario si se cancela a mitad) a `improvements.md`.

## Cierre: re-revisión final y auditoría de SF6

- **Re-revisión final de CF7, CF8 y SF6: PASS.** CF7 contrastado con todos los constructores de fila del servidor; CF8
  correcto en el caso normal (comentario corregido en `1a6fa1c3`: no cubre el peor caso con Spotify limitando);
  SF6 en la transacción correcta y sin romper elección ni resolución. Menores a `improvements.md` §35.
- **Auditoría de SF6: PASS.** El permiso mirado es el del dueño de la importación; ningún camino a
  `request_resolved_downloads` se salta la guarda; falla cerrado; ventana TOCTOU de milisegundos, la misma que el
  drenador (informativa).

Estado: todos los hallazgos bloqueantes y menores de las tres rondas están arreglados o decididos; los restos, en
`improvements.md` §34 y §35.
