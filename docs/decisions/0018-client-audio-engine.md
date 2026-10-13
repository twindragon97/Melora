# ADR-0018 — Motor de audio del cliente

- Status: Accepted
- Date: 2026-10-12
- Cierra: la elección que **ADR-0008 §3 dejó explícitamente abierta** («este ADR
  no elige el plugin de audio de Flutter … debe confirmarla
  `flutter-client-engineer` con pruebas en dispositivo»).
- Decisiones que lo condicionan: **D-07** (plataformas oficiales: Android y
  Windows), **D-70** (la pool es AAC-LC/M4A), **D-120** (sin T2 en M17),
  **D-04** (sin offline: todo se reproduce por streaming).
- Depende de: ADR-0008 §3 (requisitos R-C1..R-C4) y §5.2 (endpoint y `Range`),
  ADR-0013 (licencias).

---

## 1. Context

ADR-0008 §3 fijó los requisitos que el motor debe cumplir y **no** eligió
plugin, a propósito: la elección dependía de pruebas reales. Dos cosas la
desbloquean ahora.

**D-70 rebajó R-C1.** El requisito exigía decodificar **Opus en WebM y AAC-LC
en M4A**. Con la pool en AAC-LC (D-70, implementado y medido el 2026-10-12),
sólo hace falta AAC-LC. Eso importa porque el veto del §3 a «**no** Media
Foundation a secas» venía de Opus/WebM —lo que aporta el paquete opcional *Web
Media Extensions* en Windows, «el riesgo más alto» del §2.2— y con AAC-LC ese
veto pierde su motivo. La ruta vetada volvía a estar sobre la mesa.

**Y nada de esto se podía resolver leyendo.** Buscado el 2026-10-12: ninguna
fuente verifica AAC/M4A por `Range` en Windows para ninguno de los candidatos.

---

## 2. Decisión

- **Windows: `just_audio` + `just_audio_media_kit`** (`media_kit`, libmpv).
- **Android: `just_audio` con su backend por defecto, ExoPlayer.**

---

## 3. Evidencia medida (spike P5, 2026-10-12)

Probadas **las dos rutas en las dos plataformas**, contra nuestro propio
endpoint sirviendo una pista real de la pool (AAC-LC/M4A, 208 409 ms).

| | Windows · Media Foundation | Windows · media_kit | Android · ExoPlayer | Android · media_kit |
|---|---|---|---|---|
| Decodifica AAC/M4A | sí | sí | sí | sí |
| Duración informada | 208 410 ms | 208 445 ms | 208 410 ms | 208 445 ms |
| **R-C2** seek a 2:30 | aterriza en 150 000 | 150 001 | 150 007 | 150 005 |
| **R-C3** corte de red | **falla en silencio**: `playing=false`, sin error y sin recuperarse | se recupera solo | error duro; el `seek()` se queda colgado | se recupera solo |

**Los dos motores decodifican AAC-LC/M4A y hacen seek**, así que el gate de
códecs de M17 no lo decide el códec: lo decide el comportamiento ante un corte
de red.

**Prueba objetiva del `Range`**, del log del servidor y del proxy del spike: el
seek provoca peticiones parciales reales (`bytes=1949696-3372204` tras un seek
a 120 s, y reintentos del mismo rango durante el corte), y el servidor
responde `206`. En esas líneas el ticket aparece **redactado**, que es el
filtro de ADR-0006 §9 regla 12 funcionando.

---

## 4. Por qué media_kit en Windows, y no Media Foundation

El argumento no es el códec —los dos sirven— sino **cómo fallan**:

1. **Media Foundation falla en silencio.** Tras un corte de red, el
   reproductor se queda en `playing=false`, `processingState=ready`, **sin
   emitir error y sin recuperarse**. Para el usuario es música que se para
   sola. R-C3 pide reintentar rangos tras un corte «sin reiniciar la pista»,
   y esa ruta sólo lo cumple si la app vigila ella misma el estado.
2. **Pierde el `play()` inmediato.** Llamar a `play()` justo después de cargar
   se descarta: 2 de 2 ejecuciones limpias sin un `yield` de cero
   milisegundos. Con el `yield`, todas reprodujeron. Es un *workaround*
   conocido y pequeño, pero es un *workaround*.
3. **Avisa de uso de hilo no permitido** («channel sent a message from native
   to Flutter on a non-platform thread … data loss or crashes») en cada
   arranque. No se observó ningún fallo, y la relación con el punto 2 es
   **inferida, no medida**.

media_kit no necesitó ninguno de esos arreglos y se recupera solo del corte.

**En Android la comparación es otra**: allí «media_kit» no es Media Foundation,
y ExoPlayer es el camino nativo y probado de `just_audio`. Su fallo ante un
corte es **visible** (error duro), que es preferible al silencio, aunque deja
un `seek()` colgado que P7 debe tratar.

---

## 5. Lo que cuesta, dicho entero

- **+15,3 MB en Windows**: `libmpv-2.dll` son 15,5 MB frente a los 181 KB del
  plugin de Media Foundation.
- **En Android**, si se usara media_kit, `libmpv.so` añade 5,6–7,0 MB por ABI.
  Con ExoPlayer **no se paga**, que es otra razón para la asimetría de esta
  decisión.
- **Se depende de un binario de terceros empaquetado**, descargado al compilar.

### 5.1 Licencia: **LGPL**, medida sobre el binario que se distribuye

El paquete Dart es MIT, pero eso es **el envoltorio**. Lo que se distribuye es
un libmpv precompilado, y mpv es GPL salvo que se construya con las banderas
LGPL. Inspeccionado el `libmpv-2.dll` compilado el 2026-10-12:

```
mpv v0.36.0-403-g652a1dd907    -Dgpl=false                        → LGPLv2.1+
FFmpeg 6.0 (Lavf 60.3.100)     --disable-gpl --disable-nonfree
                               --enable-version3                  → LGPLv3
```

`Dgpl=true`, `--enable-gpl` y «GPL version 2» **no** aparecen. Es la misma
configuración que una auditoría independiente encontró en la build de Android.

**Permite distribuir sin abrir el código de Melora**, con las obligaciones
habituales de LGPL: el enlace es dinámico (es un DLL, y eso se cumple solo),
hay que **incluir los avisos de licencia** y permitir sustituir la biblioteca.

> **Residuo nuevo que esto abre:** Melora necesita una pantalla o fichero de
> **avisos de terceros**. Hoy no existe. Entra con la preparación de release
> (M26) o antes, y **ADR-0013 debe recogerlo**. No bloquea desarrollar; bloquea
> distribuir.

---

## 6. Consecuencias para P7 y para quien implemente

- **`load()` no se comporta igual en los dos motores**: media_kit reinicia la
  posición a 0 y ExoPlayer la conserva. Tras un reintento, **siempre `seek` a
  la posición guardada**, y así da igual cuál haya debajo.
- **Cómo llegan los errores a Dart no está verificado.** En el spike, el
  oyente de `playbackEventStream` no registró nada en ninguna ejecución, ni
  siquiera cuando ExoPlayer sí emitió `TYPE_SOURCE` por logcat. P7 **debe
  comprobarlo antes de apoyarse en ese stream** para mostrar errores.
- **media_kit en Android no implementa `setAndroidAudioAttributes()`**, así que
  el foco de audio vía `audio_session` no funcionaría por esa ruta. Es
  irrelevante mientras Android use ExoPlayer, y es una razón más para no
  cambiarlo.

---


### 6.1 Todo intento de carga está acotado en el tiempo (decidido el 2026-10-12, M17 P7)

El §3 midió que en Android/ExoPlayer, cuando la fuente falla, **`seek()` se
queda colgado**: no lanza y no se resuelve. Eso tiene una consecuencia que al
implementar P7 resultó no ser teórica: un `try/catch` alrededor de
`load`+`seek`+`play` atrapa excepciones y futuros rechazados, pero **no un
`await` que nunca se resuelve**. Si pasaba durante el reintento del vigía, esa
cadena quedaba congelada para siempre, **sin avisar al usuario**.

**Decisión: cada secuencia `load`+`seek`+`play` corre contra un límite de
tiempo, y el vencimiento se trata exactamente igual que una excepción** —
entra por el camino de fallo que ya existía, sin inventar reintentos nuevos.

**El motivo no es nuevo, es el de este mismo ADR.** El §4 descartó Media
Foundation en Windows porque *se para sin emitir error y sin recuperarse*, y
llamó a eso «el peor modo de fallo posible para un reproductor». Un reintento
**nuestro** que se cuelga en silencio reintroduce ese fallo dentro de nuestro
propio código, y entonces la razón para rechazar un motor se volvería
incoherente con lo que el cliente hace.

**El número es criterio, no medición:** 15 s, tres veces el intervalo del
vigía, de modo que una carga sana pero lenta tiene margen de sobra y 15 s de
silencio ya están por encima de lo que alguien aguanta antes de dar la app por
rota. Vive en una constante con nombre (`audioLoadSequenceTimeout`), junto a
la del vigía, para que se pueda ajustar sin buscarla.

**Cómo se comprobó:** con un motor falso cuyo `seek()` devuelve un futuro que
nunca se completa — el fallo exacto que el §3 midió. Y con la mutación: al
quitar la rama del límite, la prueba **deja de fallar con un aserto y pasa a
agotar el tiempo de la propia prueba**, que es la forma más literal posible de
demostrar que lo que se arregló era un cuelgue y no un error.
---

## 7. Lo que **no** se midió

Se escribe para que nadie lo dé por probado:

> Esta lista está indexada como bloque 8 de
> [`docs/improvements.md`](../improvements.md), la lista única de mejoras: allí
> figura como un **gate de medición pendiente**, porque cada punto puede
> convertirse en trabajo o en nada.

- **Que suene.** La confirmación audible es del owner y es el último paso de
  M17.
- **Dispositivo Android físico**: sólo emulador (imagen de página de 16 KB).
- **Modo release en Android** (R8).
- Si el `play()` perdido en Windows depende de los códecs de esa máquina.
- Cualquier Windows distinto de esa build de 11.
- Seek en un fichero con el átomo `moov` al final.
- Estabilidad y memoria en ejecución larga.
- Integración con `audio_service` o sesión de medios, que ninguna ruta probó.

---

## 8. Alternativa descartada, y en qué condición volvería

**Media Foundation / WinRT en Windows** sigue siendo viable como respaldo si
los 15 MB o la licencia de libmpv resultaran un problema. Sus dos arreglos
están medidos y son pequeños: un `yield` antes de `play()`, y vigilar
`playing` para detectar las paradas silenciosas. Se descarta hoy porque exige
que la app supla lo que el motor no hace, y porque el fallo silencioso es el
peor modo de fallo posible para un reproductor.
