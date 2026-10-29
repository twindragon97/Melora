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
