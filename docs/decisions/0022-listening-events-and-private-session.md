# ADR-0022: Eventos de escucha, historial privado y sesión privada

- Status: Proposed
- Date: 2026-10-16
- Depende de: ADR-0003 (módulo 9 Playback & History), ADR-0004 (`UserPrivateState`,
  registro de tablas por usuario), ADR-0011 (§3 cursor, §8 composición),
  ADR-0012 §4 (reglas de scrobble y qué reporta el cliente), ADR-0018 (motor de
  audio del cliente). Decisiones: D-43, D-163, D-167, D-168, D-169, D-170.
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
X. Solo cliente, por dispositivo (como Spotify).
Y. Servidor, por usuario, con ventana `[started_at, ends_at)`; el cliente además
   marca privada toda reproducción que lo haya sido en algún momento.

## Decision

1. **Opción 3 + B.** `POST /api/v1/me/listens` con lotes de 1-50 escuchas
   `{client_listen_id, track_id, started_at, played_ms, duration_ms, context}`;
   respuesta por ítem `recorded | duplicate | not_counted | private |
   rejected(reason)`. El servidor reaplica D-167 y **solo guarda las que
   cuentan**, en la tabla `listen`, con la regla repetida como CHECK.
   `started_at` es el inicio de la reproducción (el `timestamp` de ADR-0012 §4).
2. **Idempotencia** por `UNIQUE (user_id, client_listen_id)` con
   `ON CONFLICT DO NOTHING`; el id lo genera el cliente por reproducción.
3. **Sin conexión**: cola local por usuario en `flutter_secure_storage`, tope
   500, descarte de lo que tenga más de 30 días, borrada al cerrar sesión.
   El servidor rechaza `started_at` con más de 30 días o en el futuro (+5 min
   de margen); límites configurables.
4. **Opción Y** para la sesión privada: tabla `private_listening` (una fila por
   usuario), `PUT/DELETE /api/v1/me/private-session`, caducidad de 6 h
   calculada al leer, sin trabajo de fondo. La ingesta responde `private` a una
   escucha cuyo `started_at` cae en la última ventana; el cliente no encola
   ninguna reproducción que haya estado en privado en algún momento.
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
  necesita.
- **B frente a A**: los saltos no tienen consumidor decidido; no recogerlos es
  minimización. Si M23 los quiere, amplía este ADR.
- **Y frente a X**: D-170 dice que lo privado no cuenta para recomendaciones,
  que se calculan en el servidor; con X una escucha del otro dispositivo sí
  contaría. La marca del cliente («privada en algún momento») cubre los casos
  que la ventana del servidor no ve (escucha empezada antes de activarla,
  escucha offline de una ventana anterior).

## Consequences

### Positive
- M22 reutiliza la fila tal cual (inicio, duración, tiempo sonado), y su
  ventana de 14 días queda dentro de los 30 de la ingesta (ADR-0012 §4 regla 2).
- La regla vive en un sitio comprobable (función + CHECK) y el servidor nunca
  guarda algo que no cuente.
- Sin dependencias nuevas.

### Negative / trade-offs
- La regla está en tres sitios (cliente, servicio, CHECK) y deben coincidir;
  revisión lo nombra.
- Con hora del dispositivo: un reloj muy desviado hace que se rechacen
  escuchas (`future`) o se agrupen en el día equivocado. Se acepta.
- La ventana del servidor solo recuerda la última sesión privada.
- **Desviación de Spotify** (propia): la sesión privada vale en todos los
  dispositivos y no termina al reiniciar la app (preguntas Q1/Q2 de la spec).
- `listen.track_id` con `ON DELETE RESTRICT`: M24 tendrá que reapuntar escuchas.

## Validation / revisit trigger

- `flutter_secure_storage` no admite la cola en Windows (lo mide la pieza C3):
  hace falta otro almacén y se amplía este ADR.
- M23 necesita saltos o tiempo total sonado: se revisa B.
- El owner elige sesión privada por dispositivo (Q2): la parte de servidor de
  la decisión 4 desaparece.
- Last.fm publica una regla distinta o Melora decide otra para el historial.
