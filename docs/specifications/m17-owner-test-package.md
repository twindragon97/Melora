# M17 — Paquete de prueba del owner

> Preparado el 2026-10-12. Lo que tienes que hacer tú es **escuchar**: M17
> cierra con el *gate de códecs en dispositivo real*, y eso no lo puede
> aprobar ninguna prueba automática.

## 1. Lo que M17 añade, en una frase

**La música suena.** Hasta ahora el servidor dejaba el fichero en la pool y ahí
se quedaba; ahora lo sirve por HTTP con autorización propia, y el cliente lo
reproduce con el decoder real.

## 2. Antes de empezar, dos avisos para que no los confundas con fallos

1. **La pausa del mini-player no corta el audio.** Está así a propósito: cablear
   pausa, cola y controles es **M18**. Si le das a pausa, el audio sigue
   sonando. No es un defecto de M17.
2. **No hay barra de progreso ni controles de reproducción.** M17 es
   «reproducir mínimo»: por eso se llama así. La *experiencia* del player es
   M18 (D-119).

## 3. Lo que ya está preparado

- **Servidor** levantado y sano, con la imagen reconstruida (api, worker y
  PostgreSQL).
- **Dos pistas reales descargadas y disponibles**, ya en el formato nuevo:

  | pista | códec | contenedor | bitrate |
  |---|---|---|---|
  | AC/DC — Highway to Hell | `aac` | `m4a` | 129,4 kbps |
  | AC/DC — Thunderstruck | `aac` | `m4a` | 129,4 kbps |

- **App compilada y corriendo en el emulador.**

## 4. La prueba, en orden

### 4.1 Lo único imprescindible: que suene

1. Entra en el álbum de AC/DC y busca **Highway to Hell** o **Thunderstruck**.
2. Toca la pista para reproducir.
3. **Escucha.**

Eso es el gate. Si suena, M17 ha hecho lo que prometía.

### 4.2 Si quieres apretar un poco más

- **Reproduce la otra pista** y comprueba que también suena. Son dos ficheros
  distintos, así que descarta que funcione uno por casualidad.
- **Sal del álbum y vuelve a entrar**, y reproduce otra vez.
- **Cierra sesión mientras suena.** Debe cortarse: el ticket que autoriza los
  bytes está ligado a la sesión, y esa es la razón por la que puede ir en la
  URL. Es la garantía de ADR-0006 §9.2, y está probada en integración, pero
  verla es distinto.

## 5. Lo que ya he verificado yo, para que no gastes tiempo en ello

Nada de esto necesita tus oídos:

- **1694 pruebas de servidor** y **733 de cliente**, en verde, con `analyze`
  limpio.
- **Contra el servidor real**, no sólo en la batería: `HEAD` devuelve `200` con
  `audio/mp4`, los 3 372 205 bytes exactos y las cabeceras con los datos
  medidos del fichero; `Range: bytes=100-199` devuelve `206` con su
  `Content-Range`.
- **El seek pide rangos de verdad**: el spike del motor lo midió en el log del
  servidor, con peticiones parciales reales tras un salto.
- **El formato nuevo funciona de extremo a extremo**: las dos pistas se
  redescargaron en AAC/M4A sin un solo aviso de incumplimiento en el worker.
- **El ticket no aparece en los logs.** Lo medí con un Uvicorn real y con
  control: por defecto salía en claro; con nuestra configuración sale
  `ticket=<redactado>`.
- **Revisión y auditoría de seguridad hechas.** Encontraron un defecto (una
  cabecera `Range` absurda devolvía `500`) y un hueco estructural en la
  autorización; los dos están arreglados y verificados.

## 6. Lo que M17 deja fuera, y está decidido, no olvidado

| Fuera | Dónde va |
|---|---|
| Pausa, cola, seek de usuario, miniplayer, controles de sistema | M18 (D-119) |
| Calidad inferior y transcodificación | Con D-72 (D-120) |
| Avisos de licencias de terceros (LGPL de libmpv) | Bloquea **distribuir**, no desarrollar (ADR-0013) |
| Dispositivo Android físico y modo release | Sin medir, declarado en ADR-0018 §7 |

## 7. Si algo va mal

Dime **qué viste y en qué pantalla**. Si fue un error en la app, el mensaje
exacto; si no sonó nada, si el estado de la pista cambió o no. Yo tengo el log
del servidor y puedo cruzarlo: cada petición de audio queda registrada, con su
código de estado y el ticket redactado.
