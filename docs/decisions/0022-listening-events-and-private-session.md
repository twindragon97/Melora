# ADR-0022: Eventos de escucha, historial privado y sesión privada

- Status: Proposed
- Date: 2026-10-16 (revisado el mismo día con D-171 a D-173)
- Depende de: ADR-0003 (módulo 9 Playback & History), ADR-0004 (`UserPrivateState`,
  registro de tablas por usuario), ADR-0011 (§3 cursor, §8 composición),
  ADR-0012 §4 (reglas de scrobble y qué reporta el cliente), ADR-0018 (motor de
  audio del cliente). Decisiones: D-43, D-163, D-167, D-168, D-169, D-170,
  D-171, D-172, D-173.
- Especificación que lo aplica: `docs/specifications/m8-library.md` (§2.2-§2.5).

## Context

M8 introduce el primer flujo de datos de actividad del cliente al servidor.
D-43 y ADR-0012 §4 ya fijan que el cliente reporta identidad, duración real y
tiempo efectivamente reproducido acumulado, y que el servidor aplica las reglas
(D-167: pista > 30 s, reproducida la mitad o 4 min). Faltaba decidir **qué
evento** se envía y **cuándo**, cómo se hace idempotente, qué guarda el servidor,
cómo sobrevive a la falta de red, y dónde vive la sesión privada de D-170. Son
decisiones que cruzan cliente, servidor y M22/M23, por eso van en ADR.

Hechos medidos (spec §1): el cliente no acumula tiempo sonado hoy; la posición
del motor vale cero en `completed` en Windows; el único almacén local es
`flutter_secure_storage`; la línea de acceso ya tapa toda la query.

## Options considered

**Evento:**
1. Eventos crudos (inicio, progreso periódico, fin) y el servidor reconstruye.
2. Un informe al **terminar** cada reproducción con el tiempo sonado.
3. Una escucha al **cualificar**: el cliente acumula, y en el instante en que
   alcanza D-167 envía una escucha con lo medido; el servidor reaplica la regla.

**Qué guarda el servidor:**
A. Todas las reproducciones, con bandera de si cuentan.
B. Solo las que cuentan.

**Sesión privada:**
X. Solo cliente, por dispositivo, en memoria (como Spotify): lo privado no se
   envía nunca.
Y. Servidor, por usuario, con ventana `[started_at, ends_at)` válida en todos
   los dispositivos, y el servidor descarta lo que cae dentro.

## Decision

1. **Opción 3 + B.** `POST /api/v1/me/listens` con lotes de 1-50 escuchas
   `{client_listen_id, track_id, started_at, played_ms, duration_ms, context}`;
   respuesta por ítem `recorded | duplicate | not_counted | rejected(reason)`.
   El servidor reaplica D-167 y **solo guarda las que cuentan**, en la tabla
   `listen`, con la regla repetida como CHECK. `started_at` es el inicio de la
   reproducción (el `timestamp` de ADR-0012 §4).
   Se añade un aviso de inicio, sólo para Now Playing, con `track_id`: una vez
   por reproducción, sin reintentos ni cola, nunca en sesión privada. **No es un
   evento crudo y no se guarda;** la fila de escucha no cambia
   (enmienda ADR-0034 / D-293.2, 2026-10-30).
2. **Idempotencia** por `UNIQUE (user_id, client_listen_id)` con
   `ON CONFLICT DO NOTHING`; el id lo genera el cliente por reproducción.
3. **Sin conexión**: cola local por usuario en `flutter_secure_storage`, tope
   500, descarte de lo que tenga más de 30 días, borrada al cerrar sesión.
   El servidor rechaza `started_at` con más de 30 días o en el futuro (+5 min
   de margen); límites configurables.
4. **Opción X** para la sesión privada (D-173, D-172). Estado **solo en memoria
   del cliente**, por dispositivo: se apaga a las 6 h (comprobado en cada
   lectura), al desactivarla, al cerrar la app (no se persiste) y al cerrar
   sesión. Una reproducción que haya estado en privado **en algún momento antes
   de cualificar** no se encola nunca; una que ya contó se queda (D-174). **El servidor no tiene tabla, endpoint ni estado de
   ingesta** para la sesión privada.
5. **Composición**: el historial vive en `melora/playback/` (módulo 9); las
   rutas componen las filas con `track_row.py` del catálogo. Ningún módulo
   importa al otro.
6. **Privacidad**: `melora_app` con `SELECT, INSERT` sobre `listen` (sin
   `UPDATE` ni `DELETE`, D-169); borrado con la cuenta por cascada; sin
   auditoría; nada de la escucha en logs ni en rutas.

## Rationale

- **3 frente a 2**: al cualificar solo hay que persistir escuchas cerradas; con
  envío al final, cerrar la app a mitad de canción pierde la escucha salvo que
  el acumulador en vuelo se escriba a disco cada pocos segundos. Para historial
  y scrobble basta la cualificación y el inicio.
- **3 frente a 1**: los eventos crudos exigen latidos periódicos, estado de
  sesión en el servidor y reconstrucción; nada de M8, M22 ni M23 decidido lo
  necesita. Sigue siendo cierto de los eventos crudos, pero Now Playing sí
  necesita conocer el inicio: lo da el aviso del punto 1
  (enmienda ADR-0034 / D-293.2, 2026-10-30).
- **B frente a A**: los saltos no tienen consumidor decidido; no recogerlos es
  minimización. Si M23 los quiere, amplía este ADR.
- **X frente a Y** (decisión del owner, D-173): es como lo hace Spotify (su
  ayuda oficial la describe por aplicación y la termina al reiniciar), y es la
  garantía de privacidad más fuerte y más simple: lo que no se envía no puede
  contar para historial, scrobble ni recomendaciones, que es lo que pide D-170,
  y el servidor no gana ni tabla ni endpoint. El coste aceptado es que lo que
  suene en otro dispositivo sí cuenta. Y como el estado no se persiste, «se
  apaga al cerrar la app» (D-172) sale solo, sin código.

## Consequences

### Positive
- M22 reutiliza la fila tal cual (inicio, duración, tiempo sonado), y su
  ventana de 14 días queda dentro de los 30 de la ingesta (ADR-0012 §4 regla 2).
- La regla vive en un sitio comprobable (función + CHECK) y el servidor nunca
  guarda algo que no cuente.
- La sesión privada no añade superficie al servidor; el servidor nunca sabe
  cuándo un usuario escucha en privado.
- Sin dependencias nuevas.

### Negative / trade-offs
- La regla está en tres sitios (cliente, servicio, CHECK) y deben coincidir;
  revisión lo nombra.
- Con hora del dispositivo: un reloj muy desviado hace que se rechacen
  escuchas (`future`) o se agrupen en el día equivocado. Se acepta.
- La sesión privada no se sincroniza: activarla en el móvil no protege lo que
  suene a la vez en el escritorio (D-173).
- Que el sistema mate la app en segundo plano apaga la sesión privada (cuenta
  como cierre, D-172).
- `listen.track_id` con `ON DELETE RESTRICT`: M24 tendrá que reapuntar escuchas.

## Validation / revisit trigger

- `flutter_secure_storage` no admite la cola en Windows (lo mide la pieza C4
  de la spec): hace falta otro almacén y se amplía este ADR.
- M23 necesita saltos o tiempo total sonado: se revisa B.
- El owner pide que la sesión privada valga para todos sus dispositivos: se
  reabre la opción Y.
- Last.fm publica una regla distinta o Melora decide otra para el historial.
