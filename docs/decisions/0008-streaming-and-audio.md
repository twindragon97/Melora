# ADR-0008: Streaming, Range, transcodificación y compatibilidad de códecs

- Status: Accepted
- Date: 2026-09-12
- **Revisión 2026-09-12 (decisiones del owner).** Incorpora cuatro decisiones que este ADR había dejado como preguntas: **D-69** (el asset canónico es la *esencia original*; remux sin recodificar permitido, transcodificación solo cuando sea realmente necesaria o para una calidad inferior solicitada) — **responde la pregunta abierta del §4.5 y el punto 1 del §11**; **D-70** (formato de origen preferido **sin fijar**: se conserva el mejor stream nativo disponible y la preferencia solo se fija tras pruebas reales en Android y Windows) — **sustituye la propuesta de este ADR de poner `preferred_source_format = opus` por defecto**, que queda anulada y se conserva aquí como rastro; **D-71** (YouTube Music Premium nunca es obligatorio: el acceso anónimo/normal es el baseline, Premium es capacidad opcional de instancia); **D-72** (calidad en datos móviles configurable por usuario) — cierra el punto 4 del §11. Se marca además de forma explícita que la matriz de códecs del §2 **sigue siendo razonada y no medida**.
- Cierra: la **matriz real de compatibilidad de códecs en Android y Windows** que D-39 exige verificar antes de decidir cuándo transcodificar (residuo elevado por ADR-0003 §"Qué queda abierto" punto 4 y por ADR-0005 §"Qué queda abierto" punto 4), el protocolo de streaming con `Range`, el seeking, la política de transcodificación bajo demanda y el desalojo de su caché.
- Decisiones vinculantes que lo condicionan: **D-02** (YouTube Music única fuente en v1), **D-03/D-45/D-47** (la ruta de medios no conoce ni expone atribución), **D-04** (sin offline en v1: todo se reproduce por streaming desde MeloraServer), **D-07** (plataformas oficiales: Android y Windows), **D-25** (autenticación siempre; también para los bytes), **D-29** (secretos de instancia cifrados, reemplazables y fuera de los logs), **D-36** (calidad de streaming = preferencia de usuario; formato/calidad almacenados = configuración de servidor; **sin variantes por preferencia** en la pool), **D-37** (honestidad de calidad: mostrar datos técnicos reales, nunca prometer lossless), **D-39** (se guarda el formato original; se transcodifica **solo** por incompatibilidad del cliente o por calidad inferior pedida por el usuario), **D-48** (TLS), **D-69** (asset canónico = esencia original; remux sin pérdida permitido), **D-70** (formato de origen preferido sin fijar hasta probar en dispositivo), **D-71** (Premium opcional, nunca obligatorio), **D-72** (calidad en datos móviles configurable), y la tensión **§0.1-1** (el ajuste de servidor decide **qué stream se pide a la fuente**, no una conversión posterior).
- Depende de: ADR-0001 (`variant_key`, identidad), ADR-0002 §2.2 y §"Selección de calidad de origen", ADR-0003 (módulo 4 Media; el API no hace trabajo largo bloqueante), ADR-0004 §3 y §4 (layout de ficheros y caché), ADR-0005 (modelo de job), **ADR-0006 §9 (MediaTicket HMAC, TTL 6 h para `audio`)**.
- Evidencia externa usada: `docs/specifications/integrations/youtube-music.md` §3 y §8 (verificado por `integration-researcher` el 2026-09-12).

---

## Context

D-04 deja a v1 sin reproducción offline: **toda** la reproducción pasa por HTTP contra MeloraServer. Eso convierte al servicio de bytes en una ruta caliente y en la única forma de escuchar música, no en un accesorio.

D-39 fija la regla de fondo —guardar el original y transcodificar solo si hace falta— pero deja explícitamente sin resolver **cuándo hace falta**, y exige comprobar la compatibilidad real de formatos en Android y Windows antes de decidirlo. Sin esa matriz, el diseño solo puede elegir entre dos extremos malos: transcodificar siempre (segunda pérdida de calidad, CPU desperdiciada en hosts pequeños, exactamente lo que D-39 prohíbe) o no transcodificar nunca (reproducción rota en alguna plataforma y sin forma de honrar la preferencia de calidad de D-36).

`integration-researcher` ya acotó el problema por el lado de la fuente (`youtube-music.md` §3): **la pool contendrá dos contenedores distintos**, Opus-en-WebM y AAC-en-M4A, ambos a ~128 kbps de forma anónima, con ~256 kbps solo si la instancia configura credenciales Premium, y **sin ninguna opción lossless**. Ese es el universo de entrada; lo que falta es el universo de salida.

Además, ADR-0006 §9 resolvió que los bytes se autorizan con un **ticket HMAC de alcance por recurso** incrustado en la URL, con 6 h de TTL para audio y con la firma deliberadamente **excluyendo las cabeceras de rango**. El protocolo de streaming tiene que encajar con eso sin inventar una segunda credencial.

**Añadido en la revisión de 2026-09-12.** El owner ha resuelto las preguntas de producto que este ADR elevaba, y su decisión mueve la línea divisoria en un punto concreto: ya no se razona sobre "el fichero original" como un bloque indivisible, sino sobre **la esencia (códec + muestras) frente al contenedor y frente a la entrega** (D-69). Eso legitima el remux del §4.5, obliga a decir con precisión qué le pasa al hash de contenido y a la deduplicación de ADR-0001/ADR-0004, y deja sin fijar —a propósito— el formato de origen preferido (D-70) hasta que existan medidas en dispositivo.

---

## 0. Clasificación de la evidencia

Este ADR mezcla hechos verificados con expectativas razonables. Se etiquetan para que nadie las confunda:

| Etiqueta | Significado |
|---|---|
| **[VERIFICADO]** | Comprobado por `integration-researcher` contra fuente primaria y recogido en `docs/specifications/integrations/youtube-music.md` |
| **[ALTA CONFIANZA]** | Comportamiento documentado y estable del ecosistema, pero **no comprobado por este proyecto**. Requiere prueba en dispositivo antes de dar por buena la decisión que depende de él |
| **[SUPOSICIÓN]** | Expectativa razonable sin documentación concluyente o con variabilidad conocida entre equipos/ediciones. **Debe probarse en dispositivo** |

Todo lo marcado **[ALTA CONFIANZA]** o **[SUPOSICIÓN]** entra en la lista de verificación del §10, que es una precondición para cerrar este ADR como `Accepted`.

**Consecuencia de la revisión de 2026-09-12:** como D-70 deja el formato de origen sin fijar precisamente porque la evidencia disponible no es medida, **ninguna decisión de producto puede apoyarse en §2 como si fuera un hecho**. §2 orienta el diseño; no cierra D-70.

---

## 1. Lo que hay en la pool (entrada del problema)

| Origen | Contenedor | Códec | Bitrate | Evidencia |
|---|---|---|---|---|
| itag 251 | WebM (Matroska) | Opus | ~128 kbps | **[VERIFICADO]** `youtube-music.md` §3 |
| itag 140 | M4A (MP4) | AAC-LC | ~128 kbps | **[VERIFICADO]** §3 |
| itag 141 / Opus alto | M4A / WebM | AAC / Opus | ~256 kbps | **[VERIFICADO]** §3, **solo con credenciales Premium de instancia**, que son **opcionales** (D-71) |
| — | — | FLAC / 24-96 | — | **No existe** **[VERIFICADO]** §3.1. Confirma D-37 |

Consecuencias que este ADR hereda y no puede cambiar:

1. **La pool es heterogénea por diseño.** Conviven `.webm` y `.m4a` (riesgo R4 de `youtube-music.md` §8).
2. **La calidad almacenada depende de la configuración de instancia**, no de quién pida la descarga (D-36 + D-29). Cambiar credenciales no reescribe lo ya almacenado.
3. **El techo de calidad es ~128 kbps** (o ~256 con Premium). Cualquier "alta calidad" que la UI ofrezca por encima de eso sería mentira (D-37).
4. **El baseline obligatorio es el acceso anónimo o normal, sin Premium (D-71).** Melora debe funcionar por completo —buscar, adquirir, reproducir— sin ninguna credencial de YouTube Music. ~256 kbps es una **capacidad opcional de instancia**, nunca un requisito del producto ni una promesa de la UI. Ver §4.4 y §7.

---

## 2. Matriz de compatibilidad de códecs (lo que D-39 exigía)

> **Estado de esta matriz tras la revisión de 2026-09-12: RAZONADA, NO MEDIDA.** Ninguna casilla de §2.1 ni de §2.2 procede de una prueba ejecutada por este proyecto sobre hardware real. Todo lo que aquí se afirma es **[ALTA CONFIANZA]** o **[SUPOSICIÓN]** en el sentido del §0. **La prueba en dispositivo (§10, en particular V1, V3 y V4) es condición necesaria para cerrar D-70** y para pasar este ADR a `Accepted`. Hasta entonces, §2 sirve para diseñar, no para prometer.

La pregunta relevante no es "¿soporta Android Opus?" sino "**¿qué decodifica el motor de reproducción que el cliente Flutter usa en cada plataforma?**". La respuesta cambia por completo según ese motor, así que la matriz se construye por motor, no por sistema operativo.

### 2.1 Android

| Formato de la pool | Decodificadores de plataforma (MediaCodec) | Media3 / ExoPlayer | Motor con decodificadores propios (ffmpeg/libmpv) |
|---|---|---|---|
| **AAC-LC en M4A** | Sí, desde las primeras versiones de Android **[ALTA CONFIANZA]** | Sí **[ALTA CONFIANZA]** | Sí **[ALTA CONFIANZA]** |
| **Opus en WebM/Matroska** | Decodificador Opus en plataforma desde Android 5.0 (API 21); el **soporte del contenedor WebM solo-audio por el extractor de plataforma es menos uniforme** **[SUPOSICIÓN]** | Sí: ExoPlayer usa **su propio extractor Matroska/WebM** y no depende del extractor del sistema **[ALTA CONFIANZA]** | Sí **[ALTA CONFIANZA]** |
| **Opus en Ogg** | Desde Android 10 (API 29) **[ALTA CONFIANZA]** | Sí **[ALTA CONFIANZA]** | Sí **[ALTA CONFIANZA]** |

**Lectura:** en Android el riesgo real es bajo **siempre que el reproductor sea Media3/ExoPlayer**, porque aporta su propio extractor de WebM y no queda a merced de las diferencias entre fabricantes. Con el reproductor de plataforma "a pelo" (`MediaPlayer`), Opus-en-WebM es la casilla dudosa.

### 2.2 Windows

| Formato de la pool | Media Foundation (decodificadores del sistema) | Motor con decodificadores propios (libmpv / ffmpeg) |
|---|---|---|
| **AAC-LC en M4A** | Sí, nativo **[ALTA CONFIANZA]** | Sí **[ALTA CONFIANZA]** |
| **Opus en WebM** | **Solo si está instalado el paquete "Web Media Extensions"**. Viene preinstalado en muchas ediciones de Windows 10/11, pero **no está garantizado**: falta en ediciones N, puede faltar en instalaciones corporativas o de servidor, y el usuario puede desinstalarlo **[SUPOSICIÓN, y es el riesgo más alto de este ADR]** | Sí **[ALTA CONFIANZA]** |
| **Opus en Ogg** | Igual que arriba: depende del mismo paquete **[SUPOSICIÓN]** | Sí **[ALTA CONFIANZA]** |

**Lectura:** **Windows es donde se decide si Melora necesita transcodificar por compatibilidad o no.** Si el shell de escritorio se apoya en Media Foundation, aproximadamente la mitad de la pool (la parte Opus) queda expuesta a un fallo de reproducción que depende de un paquete del Store fuera del control de Melora. Si el shell usa un motor con decodificadores embebidos, el problema desaparece por completo.

**D-70 convierte esta casilla en la prueba decisiva:** el escenario que hay que medir es explícitamente **Windows sin "Web Media Extensions"** (§10, V3). No se fija preferencia de formato de origen antes de tener ese resultado.

### 2.3 Conclusión de la matriz

> **Con los motores recomendados en §3, la transcodificación por incompatibilidad no se dispara nunca en v1. El único disparador real de transcodificación es la preferencia de calidad inferior del usuario (D-36, D-72).**

Esto no elimina el mecanismo de transcodificación: D-39 lo exige y la calidad inferior lo usa. Lo que hace es **reducir su frecuencia a lo que el usuario pide explícitamente**, que es justo lo que un host pequeño puede permitirse.

**Matiz obligatorio tras la revisión:** esta conclusión es **condicional a §2, que no está medida**. Se escribe como hipótesis de diseño, no como garantía. Si V1/V3/V4 la contradicen, se aplica la salida del §3 y, con ella, la decisión de formato de origen que D-70 mantiene abierta.

---

## 3. Requisito de decodificación exigido al cliente

Este ADR no elige el plugin de audio de Flutter —es una decisión del cliente, y debe confirmarla `flutter-client-engineer` con pruebas en dispositivo—, pero **sí fija el contrato que el cliente debe cumplir**, porque de él depende toda la política de transcodificación del servidor:

> **Resuelto el 2026-10-12 por ADR-0018, con las pruebas en dispositivo que
> este párrafo exigía.** Windows usa `just_audio` + `just_audio_media_kit`
> (libmpv); Android usa `just_audio` con ExoPlayer.
>
> **R-C1 queda rebajado.** La tabla de abajo exige decodificar Opus en WebM
> *y* AAC-LC en M4A. Con la pool en AAC-LC (D-70, implementado y medido el
> 2026-10-12) basta AAC-LC, y eso **amplió** los motores viables: el veto de
> más abajo a «no Media Foundation a secas» venía de Opus/WebM, así que dejó de
> aplicar por su propio motivo. Medido: Media Foundation **sí** decodifica
> nuestro AAC-LC y hace seek.
>
> Lo que decidió entonces no fue el códec sino **cómo falla cada motor**: ante
> un corte de red, Media Foundation se queda parado sin emitir error y sin
> recuperarse, lo que incumple R-C3 salvo que la app lo supla. Los detalles,
> la licencia LGPL del binario y lo que quedó sin medir están en ADR-0018.

| Requisito | Android | Windows |
|---|---|---|
| **R-C1** | El motor de reproducción debe decodificar **Opus en WebM** y **AAC-LC en M4A** sin depender de componentes opcionales del sistema | Igual |
| **R-C2** | Debe soportar **HTTP progresivo con `Range`** y seek por byte-offset sobre una URL remota | Igual |
| **R-C3** | Debe poder **reintentar rangos** tras un corte de red sin reiniciar la pista ni exigir una URL nueva | Igual |
| **R-C4** | Debe **declarar sus formatos soportados** al servidor (§5.1) | Igual |
| Motor candidato recomendado | Media3 / ExoPlayer **[ALTA CONFIANZA]** | Motor con decodificadores embebidos tipo libmpv/ffmpeg **[ALTA CONFIANZA]**; **no** Media Foundation a secas **[SUPOSICIÓN sobre el riesgo, ver §2.2]** |

**Si R-C1 no se puede cumplir en Windows**, existen dos salidas, por orden de preferencia:

1. **Cambiar el formato de origen que se descarga**, no transcodificar. El ajuste de servidor `acquisition.preferred_source_format` (§4.4) se pone en `aac`, y la pool pasa a ser AAC/M4A, universalmente reproducible. Coste: Opus a igual bitrate suena algo mejor; es una pérdida de calidad de origen, no una segunda compresión. **Esta es la opción barata: cuesta cero CPU de servidor.** Bajo D-70 esta salida sigue vigente y **es exactamente el criterio de desempate del owner: si hay diferencia clara de compatibilidad, manda la compatibilidad**.
2. **Activar el perfil `compat_aac`** (§4.3), que sí es una transcodificación real y, por tanto, una segunda pérdida. Es el último recurso.

---

## 4. Política de transcodificación

### 4.1 Tres niveles, no dos

D-39 habla de "stream directo" o "transcodificador". En la práctica hay un nivel intermedio que conviene nombrar porque su coste es radicalmente distinto:

| Nivel | Qué hace | Pérdida de calidad | Coste de CPU | Cuándo |
|---|---|---|---|---|
| **T0 · Passthrough** | Sirve el fichero almacenado tal cual | Ninguna | Prácticamente cero (I/O de disco) | **Caso por defecto y mayoritario** |
| **T1 · Remux** | Cambia de contenedor con `ffmpeg -c copy`, sin tocar las muestras | **Ninguna** | Muy bajo (decenas de ms) | Cliente que soporta el códec pero no el contenedor; corrección de seekability (§4.5) |
| **T2 · Transcode** | Reencodifica a otro bitrate o códec | **Sí, segunda pérdida** | Alto y proporcional a la duración | Solo por §4.2 |

Esta gradación es una precisión de D-39, no una desviación: T1 no "convierte" el audio, no añade pérdida y no contradice "no convertir todo a MP3". **D-69 la eleva de precisión a regla aprobada:** el remux sin recodificar está permitido cuando haga falta para compatibilidad o para que el producto funcione; la transcodificación con pérdida no.

### 4.2 Disparadores de T2 (lista cerrada)

Solo se transcodifica de verdad en estos dos casos, que son literalmente los de D-39 y los que D-69 vuelve a confirmar:

1. **El cliente pide una calidad de streaming inferior** a la del asset (D-36 y D-72, preferencia de usuario). Es el caso real y esperable.
2. **El cliente declara que no soporta el códec del asset** (§5.1) y no hay un remux T1 que lo resuelva. Con §3 cumplido, este caso **no debería ocurrir nunca en v1**; se mantiene por robustez y para plataformas futuras (D-07 deja la puerta abierta a Linux, macOS, iOS y TV).

**Reglas duras:**

- **Nunca se transcodifica "hacia arriba".** Si el perfil pedido tiene un bitrate ≥ al del asset, **se sirve el original (T0)**. Reencodificar 128 → 128 sería una pérdida gratuita, y presentarlo como "alta calidad" violaría D-37.
- **Nunca se transcodifica por defecto.** El perfil por defecto de cualquier usuario es `original`.
- **Nunca se convierte el asset canónico solo para normalizar formatos** (D-69, explícito). La heterogeneidad de la pool no es un problema que se resuelva reencodificando.
- **La transcodificación no altera nunca el asset almacenado.** Es un derivado, vive en la caché, y borrar la caché entera no pierde nada (ADR-0004 §4).
- **La ruta de transcodificación no llama a ningún proveedor externo** (frontera 5 de ADR-0003): opera sobre bytes ya presentes en disco.

### 4.3 Perfiles de streaming (materializa D-36 y D-37)

| Perfil | Códec de salida | Bitrate objetivo | Nivel | Notas |
|---|---|---|---|---|
| `original` | — | — | **T0** | **Por defecto.** Lo que haya en la pool |
| `high` | — | ~128–256 | **T0** en la práctica | Como el techo de la fuente es ~128 (o ~256 Premium), `high` **resuelve a `original`** salvo que el asset sea superior. Existe para que la UI tenga nombre, no para reencodificar |
| `medium` | Opus | 96 kbps | T2 | Ahorro de datos moderado |
| `low` | Opus | 64 kbps | T2 | Ahorro de datos |
| `data_saver` | Opus | 48 kbps | T2 | Mínimo usable para música |
| `compat_aac` | AAC-LC | ≤ bitrate del origen | T2 | **Desactivado por defecto.** Solo si §3 falla en alguna plataforma |

- Un perfil se identifica por `(nombre, profile_version)`. Cambiar los parámetros de codificación **obliga a subir `profile_version`**, lo que invalida la caché sin borrados manuales.
- **Honestidad (D-37):** el reproductor muestra siempre los **datos técnicos reales de lo que se está sirviendo**, no los del asset almacenado. Si el usuario escucha `low`, la UI dice Opus 64 kbps, y debe poder indicar que es una versión reducida del original. Nunca se muestra el bitrate del asset mientras se sirve otro.
- **Honestidad sobre Premium (D-37 + D-71):** si la instancia no tiene credenciales Premium configuradas, **la UI no anuncia 256 kbps en ningún sitio**. Lo que se muestra es lo que la sesión configurada permite obtener realmente.
- La preferencia de calidad es **por usuario y por tipo de red** (D-36, detallada en D-72 y §4.7), y **no** genera variantes almacenadas en la pool (D-36 explícito).

### 4.4 Lo que decide el servidor y lo que decide el usuario (cierre de la tensión §0.1-1)

| Ajuste | Ámbito | Qué significa exactamente |
|---|---|---|
| `acquisition.preferred_source_format` (`auto` \| `opus` \| `aac`) | **Servidor** | **Qué stream se pide a la fuente** en `AudioSource.acquire` (ADR-0002). No es una conversión posterior. ~~**Por D-70, el valor de fábrica es `auto`…**~~ → **`aac` desde el 2026-10-12**, ver la nota de abajo. Ver §4.4.1 |

> **Cambio 2026-10-12 (D-70 fijada, al abrir M17): el valor de fábrica es `aac`.**
> El owner pidió «un formato unificado para todo lo que se descargue», por los
> muchos dispositivos distintos que pueden ser clientes. Es la **salida 1 del
> §3**, que este ADR ya marcaba como preferida frente a transcodificar, y
> aplica el criterio de desempate del propio D-70: *si hay diferencia clara de
> compatibilidad, manda la compatibilidad*.
>
> **Consecuencia que conviene ver entera: desaparece el riesgo que el §2.2
> llama «el más alto de este ADR».** Con la pool en AAC-LC/M4A ya no importa si
> falta *Web Media Extensions* en Windows, porque esa casilla es «Sí, nativo»
> en las dos plataformas. Y el disparador 2 del §4.2 —transcodificar porque el
> cliente no soporta el códec— **queda sin caso en v1**: no se borra, pero no
> se alcanza. El único disparador vivo es la calidad inferior pedida por el
> usuario (D-36/D-72).
>
> **Medido antes de fijarlo** (yt-dlp contra YouTube Music real, tres pistas):
> el formato `140` (AAC-LC, `mp4a.40.2`) está disponible en todas a **129-130
> kbps**, el mismo escalón que el Opus que se venía tomando. No es bajar de
> categoría. **Cuidado con el `139`**, que también es M4A pero es HE-AAC a 49k.
>
> Lo que **no** cambia: no se reescribe lo ya descargado (§4.4.1), no se
> convierte nada (§7.9 y D-69 siguen en pie) y el coste de CPU sigue siendo
> cero. Lo que cambia es **qué stream se pide**, no qué se hace con él.
| `acquisition.preferred_source_quality` | **Servidor** | Igual: selección de stream de origen. Con Premium configurado **(opcional, D-71)** habilita ~256 kbps; sin Premium, el techo es ~128 kbps y eso es un estado plenamente soportado |
| `playback.quality` (`original`/`high`/`medium`/`low`/`data_saver`) | **Usuario** | Qué se **sirve**, mediante T0 o T2. Nunca cambia lo almacenado. Puede diferir según el tipo de red (§4.7) |

Escrito así, D-36 y D-39 dejan de estar en tensión: el servidor elige el origen, el usuario elige la entrega.

**Cambiar `preferred_source_format` no reescribe la pool.** Solo afecta a descargas futuras. La pool seguirá siendo heterogénea; eso es aceptable porque el cliente decodifica ambos (§3) y porque D-69 prohíbe normalizar formatos por conversión.

#### 4.4.1 D-70 · El formato de origen preferido queda SIN FIJAR

**Qué queda anulado.** La versión anterior de este ADR proponía `preferred_source_format = opus` por defecto (§11, punto 6: *"este ADR propone `opus` por calidad"*). **El owner no acepta esa propuesta todavía.** No se elige ni Opus ni AAC en esta revisión.

**Qué se decide en su lugar (D-70):**

| Aspecto | Decisión |
|---|---|
| Comportamiento por defecto ahora | Se descarga y conserva **el mejor stream nativo disponible** que ofrezca la fuente, **sin ninguna conversión con pérdida** |
| Condición para fijar la preferencia | **Pruebas reales en Android y Windows**, con especial atención a **Windows sin "Web Media Extensions"** (§10, V3) |
| Criterio de desempate si ambos van bien | Se favorece **calidad y eficiencia** (a igual bitrate, Opus suele ganar) |
| Criterio de desempate si hay diferencia clara de compatibilidad | **Manda la compatibilidad.** La reproducción que funciona siempre vale más que unos kbps mejor aprovechados |
| Quién cierra la decisión | El owner, con las medidas de V1, V3 y V4 sobre la mesa. Hasta entonces D-70 permanece abierta y §2 sigue siendo razonamiento, no dato |

**Por qué esto es coherente y no un aplazamiento gratuito:** la elección de origen no afecta a ninguna otra parte del diseño (protocolo, tickets, caché, identidad), solo a qué bytes entran en la pool a partir del momento en que se fije. Posponerla no bloquea nada y evita fijar por intuición una decisión cuyo único criterio válido es una medición que aún no existe.

### 4.5 Seekability del fichero almacenado (resuelta por D-69; antes: "requiere decisión del owner")

El audio de YouTube Music se obtiene de streams DASH. Un fichero producido a partir de segmentos DASH puede llegar **sin índice de búsqueda utilizable**: en MP4/M4A, con el átomo `moov` al final; en WebM/Matroska, sin elemento `Cues`. Un fichero así se reproduce de principio a fin, pero **el seek por HTTP `Range` se vuelve impreciso o imposible**, porque el cliente no puede traducir "minuto 2:30" a un byte-offset sin haber leído el índice. **[SUPOSICIÓN: depende de lo que produzca la versión de yt-dlp fijada; hay que medirlo sobre ficheros reales, §10.]**

**Decisión:** en la **ingesta** (fase `validating` de ADR-0005), Media comprueba la seekability del fichero. Si no es seekable:

1. Se aplica **T1 (remux con `-c copy`, `-movflags +faststart` para MP4, generación de `Cues` para WebM)**. No hay reencodificación ni pérdida.
2. El fichero publicado en la pool es el remuxeado, y **el hash de contenido de ADR-0004 §3 se calcula sobre el fichero publicado**, no sobre los bytes crudos de la fuente.

**Resolución del owner (D-69, 2026-09-12).** La pregunta que este ADR elevaba —¿se admite el remux sin pérdida para arreglar la seekability, o se exige literalidad de bytes aun a costa del seek?— **queda respondida: se admite el remux sin recodificar, y no se exige literalidad de bytes a costa del seek.** La lectura aprobada de D-39 es por tanto la que este ADR proponía: *"guardar el formato original" significa mismo códec y mismas muestras, sin segunda compresión*, admitiendo una reorganización del contenedor cuando sea necesaria para que el producto funcione. La alternativa literalista (bytes intactos, seek roto en parte del catálogo) **queda descartada de forma expresa**; se deja escrita aquí para que el rastro de la decisión no se pierda.

**Efecto secundario aceptado:** dos descargas del mismo origen en momentos distintos podrían producir remuxes con bytes distintos y, por tanto, hashes distintos. La deduplicación funcional de Melora es `track_id + variant_key` (ADR-0001 §8, ADR-0004 §5), no el hash; el hash solo deduplica bytes idénticos. Un duplicado de bytes ocasional es un desperdicio de disco menor, no un fallo de identidad. El desarrollo completo de esta consecuencia está en §4.6.2.

### 4.6 D-69 · Asset canónico frente a entrega

Esta subsección se añade en la revisión de 2026-09-12 para nombrar con precisión una distinción que el ADR usaba de forma implícita.

#### 4.6.1 Las tres cosas que no son lo mismo

| Concepto | Qué es | Reglas |
|---|---|---|
| **Stream de origen** | Lo que la fuente entrega (itag concreto, contenedor y códec de YouTube Music) | Se elige por configuración de servidor (§4.4). Por D-70, hoy: el mejor stream nativo disponible |
| **Asset canónico** | Lo que Melora **almacena** en la pool y considera fuente de verdad | **Conserva la esencia original: mismo códec, mismas muestras, sin transcodificación con pérdida.** Puede estar **remuxeado** (contenedor reorganizado, `-c copy`) cuando haga falta para compatibilidad o seekability. **Nunca se convierte solo para normalizar formatos** |
| **Entrega** | Lo que el cliente recibe en una reproducción concreta | T0 por defecto; T1 si hace falta por contenedor; T2 **solo** por §4.2. Es efímera/cacheable y nunca sustituye al canónico |

**Regla de una línea:** *el canónico preserva la esencia; la entrega se adapta.* Un asset con esencia intacta y contenedor reorganizado **sigue siendo canónico**. Un asset reencodificado **no lo sería**, y por eso T2 jamás escribe en la pool.

**Cuándo se permite T1 sobre el canónico (lista cerrada):**

1. Corrección de seekability en ingesta (§4.5).
2. Compatibilidad de contenedor con un cliente que soporta el códec pero no el contenedor (§5.1, caso 2) — aquí T1 es normalmente **de entrega**, no una reescritura del canónico.
3. Nada más. En particular, **no** "para que toda la pool tenga la misma extensión".

**Cuándo se permite T2 (lista cerrada):** exactamente los dos disparadores del §4.2 — calidad inferior solicitada por el usuario, o incompatibilidad de códec sin remux posible. Nunca preventivamente, nunca en ingesta.

#### 4.6.2 Consecuencias para el hash de contenido y la deduplicación (ADR-0001, ADR-0004)

Un remux **cambia los bytes**, y por tanto cambia el hash. Esto hay que decirlo sin rodeos porque afecta a dos mecanismos distintos que conviene no confundir:

| Mecanismo | Qué identifica | ¿Le afecta el remux? |
|---|---|---|
| **Identidad canónica / deduplicación funcional** — `track_id` + `variant_key` (ADR-0001 §8, ADR-0004 §5) | Que dos adquisiciones son **la misma pista canónica** | **No.** Es metadato de identidad, independiente de los bytes. Esta es la deduplicación que el producto necesita y la que sostiene el invariante de pool global compartida |
| **Hash de contenido `sha256`** (ADR-0004 §3) | Que dos ficheros son **byte a byte idénticos**: nombre de ruta en la pool, `ETag` fuerte (§5.2), clave de caché (§6.1), integridad y detección de corrupción | **Sí.** Dos remuxes de la misma esencia pueden dar hashes distintos |

**Reglas que se derivan, y que son vinculantes:**

1. **El hash se calcula siempre sobre el fichero publicado**, es decir, después del remux de ingesta. Nunca sobre los bytes crudos descargados. Un fichero publicado tiene exactamente un hash y no cambia después.
2. **El hash no es el identificador de la pista.** No se usa nunca para decidir si Melora "ya tiene" un track; para eso está `track_id + variant_key`. El hash es un detalle de almacenamiento, integridad y caché.
3. **Un remux idempotente es deseable pero no se garantiza.** Si dos adquisiciones de la misma pista producen ficheros distintos, la capa de identidad ya impide que se creen dos entradas de catálogo; lo peor que puede pasar es un fichero duplicado en disco, detectable y purgable por el barrido de mantenimiento.
4. **Si un asset se remuxea después de publicado** (caso que hoy no se contempla y que requeriría su propia decisión), sería **un asset nuevo con hash nuevo**, publicado atómicamente, con invalidación de sus `ETag` y de sus entradas de caché (§6.2). No se reescribe un fichero publicado en su sitio.
5. **El hash sigue siendo opaco**: no revela artista, título, usuario ni actividad (§6.2, ADR-0004 §3). El remux no cambia esa propiedad.

**Nota para ADR-0001 y ADR-0004:** esta subsección **no modifica** el modelo de identidad de ADR-0001 ni el layout de ADR-0004; los hace explícitos en presencia del remux. Si alguna vez se propusiera usar el hash como criterio de deduplicación de catálogo, entraría en conflicto directo con D-69 y requeriría un ADR nuevo.

### 4.7 D-72 · Calidad en datos móviles

Cierra el punto 4 del §11 ("comportamiento en datos móviles"), que este ADR había clasificado como producto.

| Aspecto | Decisión |
|---|---|
| Ámbito | **Preferencia por usuario** (D-36), no configuración de servidor, y **nunca** una variante almacenada en la pool |
| En wifi (o red no medida) | **Original o el mejor disponible.** Es el comportamiento por defecto y coincide con el perfil `original` del §4.3 |
| En datos móviles | **Configurable por el usuario.** Puede mantener `original` o elegir un perfil reducido (`medium`/`low`/`data_saver`) |
| Android | El usuario **puede bajar la calidad**; la opción se muestra, porque es la plataforma donde el coste de datos es real |
| Windows | La opción **puede no mostrarse**. Un escritorio no suele distinguir red medida de red plana, y ofrecer un control que no se puede aplicar con fiabilidad sería ruido de UI |
| Cómo se implementa la calidad reducida | Con **T2 y caché** (§5.3, §6). **No crea otra copia canónica permanente**: el asset de la pool no se toca, y la entrada de caché es desechable |
| Honestidad | Mientras se sirve un perfil reducido, la UI muestra los datos reales de lo servido y que es una versión reducida (D-37, §4.3) |

**Lo que sigue siendo decisión del cliente y no de este ADR:** cómo se detecta el tipo de red en cada plataforma, y si un cambio de red a mitad de pista conmuta el perfil en caliente o solo en la siguiente pista. Lo segundo es lo más simple y lo que este ADR recomienda por defecto; si el cliente decide conmutar en caliente, basta con pedir un ticket nuevo para el perfil nuevo (§5.2), sin cambios de servidor.

---

## 5. Protocolo de entrega

### 5.1 Selección de lo que se sirve

La elección de nivel y perfil es una función pura en el módulo Media:

```
elegir(asset, preferencia_de_usuario, capacidades_del_dispositivo) -> (nivel, perfil)
```

1. Si `perfil_pedido` es `original`/`high` **y** el dispositivo soporta `(códec, contenedor)` del asset → **T0**.
2. Si el dispositivo soporta el códec pero no el contenedor → **T1**.
3. Si el perfil pedido tiene bitrate < bitrate del asset → **T2**.
4. Si el dispositivo no soporta el códec y no hay remux válido → **T2** con `compat_aac`.
5. En cualquier otro caso → **T0** (el original siempre gana los empates).

**Capacidades del dispositivo (R-C4):** el cliente las declara **una vez, al crear la sesión**, y se guardan en la fila `session` (el modelo de D-28 ya es genérico y admite este campo sin exponer IP ni geolocalización). Formato: lista de pares `códec/contenedor` soportados, más la versión del motor. Motivos para hacerlo en la sesión y no en cada petición: evita repetir la negociación en cada `Range`, sobrevive a los reintentos y permite que el servidor sirva una URL estable. Un cambio de motor en el cliente crea una sesión nueva o actualiza la fila explícitamente.

**Nunca se deduce la capacidad del `User-Agent`.** Es un dato del cliente, declarado, y en el peor caso produce un fallo de reproducción visible, no un fallo de seguridad.

### 5.2 Endpoint de audio y `Range`

Un único endpoint sirve los bytes, autorizado por **MediaTicket** (ADR-0006 §9) o por `Authorization: Bearer`:

```
GET /api/v1/media/audio/{asset_id}?prf={perfil}&ticket={ticket}
```

> **Corregido el 2026-10-12 (P0 de M17, costura C1).** Este ADR escribía
> `GET /media/audio/{asset_id}?prf={perfil}&t={ticket}` y **contradecía al
> contrato**: ADR-0011 §7 publica la ruta con el prefijo `/api/v1` y su
> ejemplo de referencia usa `?ticket=`, no `?t=`. Manda ADR-0011, que es el
> documento de contrato, y aquí queda la grafía única que se implementa.
>
> Se corrige **antes** de escribir el endpoint y no después porque este es
> exactamente el defecto que costó M13: tres rutas de
> `downloads_repository.dart` escritas sin el prefijo `/api/v1`, que no se
> vieron hasta que el owner recibió un toast de «no se encuentra esta pista».
> Dos ADR con dos grafías son esa misma trampa, puesta antes de empezar.

- El campo `prf` del ticket **incluye el perfil**: un ticket de `low` no sirve `original` ni al revés (ADR-0006 §9.5). El perfil no es un parámetro libre.
- El campo `rid` del ticket es el `asset_id`. Un ticket no vale para otro asset.
- `sid` liga el ticket a la sesión: cerrar sesión o desactivar al usuario **corta la reproducción en curso en menos de un segundo** (ADR-0006 §5 y §9.2). Es intencionado.

**Comportamiento HTTP exigido:**

| Aspecto | Decisión |
|---|---|
| `Accept-Ranges` | `bytes` siempre que se sirva un fichero ya materializado |
| Petición sin `Range` | `200` con `Content-Length` exacto |
| Petición con un rango | `206 Partial Content` + `Content-Range` + `Content-Length` del fragmento |
| Rango múltiple (`bytes=0-99,200-299`) | **No se implementa `multipart/byteranges`.** Se responde `200` con la entidad completa. Permitido por la especificación y evita un generador de multipart que ningún reproductor necesita |
| Rango no satisfacible | `416` + `Content-Range: bytes */{tamaño}` |
| `HEAD` | Soportado, con las mismas cabeceras y sin cuerpo. Permite al cliente conocer tamaño y duración antes de empezar |
| `ETag` | **Fuerte**, derivado del hash de contenido del fichero servido (asset en T0/T1, entrada de caché en T2). Incluye el perfil y `profile_version`. Ver §4.6.2: el hash es el del fichero **publicado**, ya remuxeado si procedía |
| `If-Range` / `If-None-Match` | Soportados; `304` cuando procede |
| `Cache-Control` | `private, max-age=…, immutable` (ADR-0006 §9.9). **Nunca `public`**: revelaría catálogo a cachés compartidas y rompería D-25 |
| `Content-Type` | El real del fichero servido (`audio/webm`, `audio/mp4`, `audio/ogg`). Nunca `application/octet-stream` |
| Cabeceras extra | `X-Melora-Codec`, `X-Melora-Bitrate`, `X-Melora-Sample-Rate`, `X-Melora-Channels`, `X-Melora-Profile` — los **datos reales** que D-37 quiere mostrar en el reproductor, sin exigir una segunda petición |
| Lo que **nunca** aparece | Cualquier dato de atribución, solicitante, popularidad o actividad de otros usuarios (frontera 3 de ADR-0003, D-45, D-47); tampoco si la instancia usa credenciales Premium o no (D-71: es configuración de servidor, no información de cliente, más allá del bitrate real servido) |


**Tres cosas que fijó la implementación y no estaban aquí (M17 P3, 2026-10-12):**

- **Todo rechazo de ticket responde `401`**, con su código `media_ticket.*` en
  el cuerpo: firma inválida, caducado, asset ajeno, perfil ajeno y sesión no
  viva. Este apartado sólo fijaba el `401` del caducado. Un código de estado
  distinto por motivo daría un oráculo —se podría distinguir «ese asset no
  existe» de «ese asset no es tuyo»— y la recuperación del cliente es la misma
  en todos los casos: refrescar la referencia y reintentar el mismo `Range`.

- **`X-Melora-Duration-Ms`** se añade a la lista de cabeceras. No estaba, pero
  esta misma tabla dice que `HEAD` debe permitir al cliente conocer «tamaño y
  **duración** antes de empezar», y sin esta cabecera sólo se conocía el
  tamaño. El dato sale de `audio_asset.duration_ms_measured`, que es medido, no
  declarado (D-37).

- **La ruta declara el marcador `MEDIA_TICKET`** y no depende de
  `require_session`, porque la credencial va en la URL y no en una cabecera.
  La prueba de arquitectura que exige la guarda de sesión acepta
  `authorize_audio_request` **sólo** para una ruta que declare ese marcador:
  declararlo sin la guarda, o usar la guarda sin declararlo, siguen siendo
  violación, y hay una prueba que fija los dos lados. Es una excepción
  nombrada, no un agujero: lo que sustituye a la guarda de sesión es otra
  guarda igual de estricta.

> **Matiz añadido el 2026-10-12 tras la auditoría de seguridad de M17.** Lo de
> arriba —«excepción nombrada, no un agujero»— sigue siendo cierto **para la
> ruta que existe**, pero tiene un filo que conviene escribir, porque la
> auditoría lo midió con una ruta FastAPI real:
>
> La guarda liga el ticket al recurso **por coincidencia de nombre de
> parámetro**. Declara un `asset_id` propio, y FastAPI lo toma del *path*
> únicamente porque la ruta se llama `/api/v1/media/audio/{asset_id}`. En la
> ruta actual coinciden, y por eso hoy es correcto.
>
> **Pero si una ruta futura declarara el marcador `MEDIA_TICKET` y llamara de
> otra forma a su parámetro de ruta**, FastAPI convertiría `asset_id` en
> parámetro de *query* — es decir, en un valor que elige quien llama. La
> guarda validaría firma, alcance y sesión contra **ese** valor mientras el
> manejador sirviera otro:
>
> ```
> GET /api/v1/media/stream/VICTIMA?asset_id=MIO   ->  200, sirviendo VICTIMA
> ```
>
> Eso rompería las reglas 1 y 5 de ADR-0006 §9 (alcance mínimo; la firma cubre
> `rid`). **La prueba de arquitectura no lo caza**: comprueba que la guarda
> está en el árbol de dependencias, no que lo que la guarda autoriza sea lo
> que el manejador sirve.
>
> **Cómo se cierra:** la guarda lee el identificador de
> `request.path_params` en vez de declararlo como parámetro suyo, de modo que
> un nombre distinto **falle cerrado** en lugar de abrirse a la query.

**Y un `404` que esta tabla no contemplaba:** un asset `available` cuyo fichero
no está en disco, cuyo tamaño no coincide con `byte_size`, con contenedor
desconocido o con `storage_ref` que se sale de la raíz de medios. El motivo es
el de la propia tabla: no se sirve un `Content-Length` ni un `ETag` que la
realidad contradice. Queda registrado, sin el ticket.
**Por qué el seek funciona con el ticket:** ADR-0006 §9.6 excluye deliberadamente las cabeceras de rango de la firma. El servidor valida el ticket (usuario, sesión, recurso, perfil, caducidad) y **después** resuelve el rango. Un seek es una petición nueva con el mismo ticket; un reintento parcial tras un corte también. No hace falta refirmar nada.

**Caducidad durante la reproducción:** el ticket de audio dura 6 h (ADR-0006 §9.3). Una pista cabe de sobra, pero una cola pausada mucho tiempo no. Regla para el cliente: si una petición devuelve `401` por ticket caducado, **refresca la referencia del recurso por la API autenticada y reintenta el mismo `Range`**, sin reiniciar la pista ni perder la posición. El servidor no alarga el TTL para evitarlo.

**Sin streaming adaptativo (HLS/DASH) en v1.** Motivo: el audio de la pool tiene bitrate fijo y bajo, no hay escalones de calidad que negociar en tiempo real, y HLS obligaría a segmentar, a mantener playlists y a firmar cada segmento por separado —un problema nuevo para el ticket de ADR-0006— sin ningún beneficio audible. HTTP progresivo con `Range` es la arquitectura más simple que satisface los requisitos actuales.

**Sin limitación de velocidad de envío en v1.** El servidor sirve a la velocidad que dé el enlace. Se acepta el desperdicio de ancho de banda cuando el usuario salta de pista; medir antes de añadir *pacing*.

**Envío del fichero:** lectura en trozos con `sendfile`/zero-copy cuando el servidor ASGI lo permita. Se documenta como **opción avanzada** la delegación al proxy inverso (`X-Accel-Redirect` o equivalente), **desactivada por defecto** porque exige configuración del proxy y porque la validación del ticket debe seguir ocurriendo en la aplicación en cualquier caso.

### 5.3 T2 en caliente: cómo se sirve la primera vez

Un fichero transcodificado no tiene tamaño conocido hasta que existe, y sin tamaño no hay `Content-Length`, ni `Range`, ni seek. Opciones evaluadas:

1. **Stream progresivo mientras se codifica** (`Accept-Ranges: none`). Rechazada: mata el seek, que es una función básica del reproductor.
2. **Estimar el tamaño por duración × bitrate.** Rechazada: la estimación falla con cualquier variación y produce truncamientos o rangos inválidos.
3. **Elegida: materializar primero, servir después.** La primera petición de un perfil dispara la transcodificación completa a la caché; cuando el fichero existe, se sirve con `Range` completo, idéntico a T0.

Consecuencia aceptada: **latencia en la primera reproducción de un perfil**. Mitigaciones:

- Una pista de ~4 minutos se codifica a Opus muy por encima del tiempo real en cualquier CPU moderna **[SUPOSICIÓN: medir en el hardware objetivo, §10]**; solo se paga una vez por `(asset, perfil, profile_version)`.
- **Prefetch:** cuando el cliente informa de su cola, el servidor **precalienta** el perfil activo para la siguiente pista. Es una optimización, no un requisito de corrección.
- La petición **espera** con un límite configurable (propuesta: 20 s). Si se agota, responde `503` con `Retry-After`, nunca un fichero incompleto.
- Si la transcodificación falla y el dispositivo **sí** puede reproducir el original, el servidor **degrada a T0** y lo indica en `X-Melora-Profile`. Que el ahorro de datos falle no debe impedir escuchar música.

### 5.4 Dónde se ejecuta la transcodificación

ADR-0003 §53 prohíbe trabajo largo bloqueante en `melora-api` y §54 asigna la transcodificación a `melora-worker`. Eso se mantiene, con una precisión necesaria porque aquí el trabajo es **interactivo**, no diferido:

- Las transcodificaciones son **jobs de clase `transcode`** sobre la misma infraestructura de cola de ADR-0004 §5 y ADR-0005, **pero en un carril de concurrencia propio**, con prioridad por encima de cualquier adquisición.
- **Un carril separado es obligatorio**, no una optimización: sin él, diez descargas en curso dejarían al usuario esperando para escuchar una canción, y D-04 hace que eso equivalga a "la aplicación no funciona".
- `melora-api` espera el resultado mediante `LISTEN/NOTIFY` (ADR-0004 §1), sin *polling* activo.
- Claves de convergencia: dos usuarios que piden el mismo `(asset, perfil, profile_version)` comparten **un** job, igual que en adquisición (D-34 aplicado a un caso nuevo). El segundo no genera trabajo extra ni ve nada del primero.
- **El worker sigue sin conocer datos privados** (frontera 7 de ADR-0003): un job de transcodificación lleva `asset_id` y perfil, nunca `user_id`.

Esta precisión **amplía** ADR-0003 §54 (que solo contemplaba la transcodificación como trabajo de fondo); no lo contradice.

---

## 6. Caché de transcodificación

### 6.1 Dónde vive

Exactamente donde ADR-0004 §3 la situó, con una extensión: el `profile_version` entra en la ruta para que un cambio de parámetros invalide sin borrados manuales.

```
/data/cache/transcode/<asset_sha256>/<perfil>.v<profile_version>.<ext>
```

`<asset_sha256>` es el hash del **fichero publicado** en la pool (§4.6.2, regla 1). Si un asset se republicara con bytes distintos, sus entradas de caché quedarían huérfanas por construcción y las barrería el mantenimiento.

Propiedades heredadas de ADR-0004 §4, que este ADR confirma: **derivada, nunca fuente de verdad; se puede borrar entera sin pérdida de información; queda fuera del backup** (ADR-0004 §8). Esto es lo que hace que la calidad reducida de D-72 **no cree una segunda copia canónica**: lo que produce es una entrada desechable.

### 6.2 Cuándo se desaloja

| Regla | Detalle |
|---|---|
| **Presupuesto de tamaño** | Configurable. Valor de arranque propuesto: **el menor entre 5 GB y el 5 % del volumen de medios**, con mínimo de 512 MB. Al superarlo, se desaloja hasta bajar al 90 % del presupuesto |
| **Orden de desalojo** | **LRU por último acceso.** Es el criterio correcto aquí: lo que un usuario escucha con `data_saver` lo vuelve a escuchar |
| **Entrada en uso** | Una entrada con una respuesta en curso **no se desaloja**. Se cuenta por referencias; el desalojo espera o salta a la siguiente candidata |
| **Caducidad por desuso** | Entradas sin acceso en N días (propuesta: 30) se eliminan aunque no se supere el presupuesto, para no acumular perfiles de usuarios que cambiaron de preferencia |
| **Invalidación por perfil** | Subir `profile_version` deja las entradas viejas huérfanas; el barrido del scheduler las elimina por patrón de ruta |
| **Invalidación por asset** | Si un asset pasa a `missing` o se corrige su vinculación (ADR-0001 §9, `catalog.correct`), sus entradas de caché se eliminan |
| **Arranque y reconciliación** | El barrido periódico lo ejecuta el scheduler dentro de `melora-worker` (ADR-0003 §55). Al arrancar, se eliminan ficheros parciales de transcodificaciones interrumpidas |
| **Publicación atómica** | La transcodificación escribe en `/data/tmp` y se mueve con `rename` a la caché. Una entrada a medias nunca es visible, igual que en la ingesta de assets (ADR-0004 §3) |
| **Lo que nunca se cachea** | Nada de T0 ni de T1 puntual: T0 se sirve directo y T1 por incompatibilidad de contenedor, si se materializa, sigue las mismas reglas que T2 |

**Los nombres de la caché no revelan nada**: son hashes de contenido (ADR-0004 §3). Ni artista, ni título, ni usuario.

### 6.3 Coste de CPU en hosts pequeños

Melora se autohospeda en máquinas modestas (mini-PC, NAS, SBC), las mismas para las que ADR-0006 §4 eligió Argon2id con `p=1`. La transcodificación es, con diferencia, el consumidor de CPU más agresivo del sistema después de la adquisición.

**Presupuesto y controles:**

| Control | Decisión |
|---|---|
| Concurrencia del carril `transcode` | Por defecto `max(1, núcleos_disponibles / 2)`, con tope 4. En una máquina de 2 núcleos, **1** |
| Hilos por proceso ffmpeg | `-threads 1`. Varias transcodificaciones cortas en paralelo se comportan mejor que una paralelizada |
| Prioridad de proceso | ffmpeg se lanza con prioridad rebajada, para que no compita con el servicio de bytes ni con Postgres |
| Interacción con la adquisición | El carril `transcode` tiene prioridad, pero **la suma de ambos carriles está acotada** por el número de núcleos, para no saturar el nodo |
| Degradación bajo saturación | Si el carril está saturado y el dispositivo puede reproducir el original, se **sirve T0 inmediatamente** en vez de encolar (§5.3). Preferir música que sonará ya frente a música que sonará peor más tarde |
| Señal al administrador | La saturación sostenida del carril se expone como métrica y como aviso en Administración, no como un fallo silencioso |
| Ahorro estructural | La conclusión de §2.3 es la mayor optimización disponible: **si nadie baja la calidad, no se transcodifica nada**. D-72 acota además el caso frecuente: la calidad reducida es un escenario de datos móviles en Android, no el modo habitual |
| Coste del remux (T1) | Despreciable frente a T2 y acotado a la ingesta (§4.5). D-69 no añade carga de CPU sostenida |

**Licencias (D-01):** ffmpeg se invoca como **proceso externo**, nunca enlazado como biblioteca. Esto mantiene a Melora fuera de cualquier discusión de obra derivada con builds GPL de ffmpeg, igual que D-01 obliga a evitar dependencias GPL enlazadas.

---

## 7. Lo que este ADR prohíbe explícitamente

1. **No se convierte todo a MP3** ni a ningún formato único al ingerir (D-39 literal; es exactamente lo que hace Downtify y por lo que la matriz de reutilización lo clasifica como *Reimplement*).
2. **No se reencodifica de 128 a 128** ni a ningún bitrate igual o superior.
3. **No se almacenan variantes de calidad en la pool** por preferencia de usuario (D-36 explícito). La caché de transcodificación **no** es una variante: es un derivado desechable. **D-72 no crea ninguna excepción a esta regla.**
4. **No se sirve audio sin autenticación**, ni siquiera con URL "difícil de adivinar" (D-25, ADR-0006 §9).
5. **No se anuncia en la UI ninguna calidad que el asset no tenga** (D-37). El endpoint devuelve datos reales medidos. **Tampoco se anuncian 256 kbps si la sesión configurada no los permite** (D-71).
6. **La ruta de streaming no consulta proveedores externos** (frontera 5 de ADR-0003).
7. **No se desactiva la validación TLS** en ningún punto, tampoco en las descargas de origen (D-48, y `youtube-music.md` §4.2 avisa de que Downtify sí lo hace).
8. **No se exige YouTube Music Premium para nada** (D-71). El acceso anónimo o normal es el baseline obligatorio: ninguna función del producto puede quedar condicionada a que exista una credencial Premium. Cuando exista, es **capacidad opcional de instancia**, configurable en Administración, **cifrada** (D-29), fuera de los logs, **nunca enviada a ningún cliente**, y eliminable o reemplazable en cualquier momento sin dejar la instancia inoperativa.
9. ~~**No se convierte el asset canónico solo para normalizar formatos** (D-69). La uniformidad de la pool no es un objetivo.~~

   > **Revisado el 2026-10-12 por decisión del owner (D-70bis). La uniformidad
   > de la pool SÍ es un objetivo, y se admite una excepción acotada.**
   >
   > Regla nueva, en dos pasos: **se pide AAC-LC**; y **sólo si la fuente no lo
   > ofrece**, se descarga el mejor stream disponible y **se convierte a AAC**.
   >
   > Esto contradice el texto tachado, y el owner lo decidió sabiéndolo. Lo que
   > cuesta, dicho antes de decidir y repetido aquí:
   >
   > - **Segunda pérdida.** Recomprimir Opus a AAC es audio de segunda
   >   generación: suena peor que el AAC nativo *y* que el Opus original. No
   >   es comparable a pedir AAC desde el principio.
   > - **CPU al ingerir**, proporcional a la duración.
   >
   > **Lo que hace la excepción aceptable es su frecuencia.** Medido el
   > 2026-10-12 sobre tres pistas reales, las tres ofrecían el formato `140`
   > (AAC-LC, 129-130k). El camino caro es el excepcional, no el normal — y la
   > alternativa era peor en las dos direcciones: o una pool mezclada que
   > rompe el objetivo, o canciones que no se pueden tener.
   >
   > **Lo que NO cambia:** sigue prohibido convertir lo **ya descargado**
   > (§4.4.1: cambiar el formato preferido no reescribe la pool), y sigue
   > prohibido crear variantes de calidad en la pool (§7.3). La conversión es
   > parte de la **ingesta** de una pista nueva, una sola vez, y produce **el**
   > asset canónico de esa pista — no una segunda copia.
   >
   > **Cómo convertir está escrito, y no debe inventarse al implementarlo:**
   > AAC a **192 kbps** (por encima del origen, que es lo que limita el daño de
   > segunda generación), **un solo paso**, **sin remuestrear** (48 kHz), y el
   > codificador **nativo** de ffmpeg con `-aac_coder twoloop` (su valor por
   > defecto, medido) más `-aac_is 0 -aac_pns 0`. La receta completa, con lo
   > medido separado de lo sólo razonado, está en
   > `docs/discovery/open-questions.md` bajo D-70bis.
   >
   > **Residuo que esto abre:** hay que medir cada cuánto ocurre de verdad. Si
   > resultara frecuente, la decisión merece revisarse, porque el supuesto que
   > la sostiene es «es raro».

---

## 8. Rationale

La matriz de §2 es lo que permite que la política de §4 sea sencilla en vez de defensiva. Sin verificar compatibilidad, la reacción prudente habría sido normalizar todo el catálogo a un formato común, es decir, pagar una segunda pérdida de calidad y una factura de CPU permanente en el hardware más débil del despliegue —justo lo que D-39 quiso evitar—. Con la matriz sobre la mesa, resulta que el único punto realmente frágil es Windows con decodificadores del sistema, y que ese punto se resuelve **eligiendo bien el motor del cliente o, si no, cambiando qué stream se descarga**, ninguna de las dos cosas cuesta CPU de servidor.

Materializar antes de servir en T2 parece menos elegante que transmitir mientras se codifica, pero es lo único que hace que el seek funcione igual en los dos caminos, y el seek no es negociable en un reproductor de música. Al pagarse una sola vez por perfil y caché, el coste real es una latencia inicial acotada.

El ticket de ADR-0006 encaja sin fricción porque su firma ya excluye los rangos deliberadamente; meter el perfil en `prf` cierra el único hueco que quedaba, que sería usar un ticket de calidad baja para obtener el original.

**Añadido en la revisión de 2026-09-12.** Las decisiones del owner aprietan el diseño en la dirección correcta y en distinto sentido cada una. D-69 elige la definición útil de "original" —la esencia, no los bytes—, que es la única lectura que permite a la vez cumplir D-39 y tener seek fiable. D-70 hace lo contrario que D-69 y también acierta: se niega a cerrar una decisión cuya evidencia no existe, y lo hace precisamente donde no bloquea nada, porque el formato de origen solo afecta a lo que entra en la pool a partir de que se fije. D-71 protege el producto de convertir una cuenta de pago ajena en un requisito de funcionamiento, que es la clase de dependencia que mata a un proyecto autohospedado. Y D-72 sitúa el ahorro de datos donde tiene sentido —el móvil— sin dejar que ensucie el almacenamiento con copias permanentes.

---

## 9. Consequences

### Positive
- En el camino normal **no se transcodifica nada**: menos CPU, menos latencia, cero pérdida añadida y un host pequeño que aguanta.
- El seek y los reintentos parciales funcionan igual en original y en perfil reducido, y sobreviven a cortes de red sin reiniciar la pista.
- La caché es completamente desechable: se puede borrar en caliente sin perder catálogo ni biblioteca, y no entra en el backup.
- La heterogeneidad de la pool (riesgo R4) deja de ser un problema del servidor y pasa a ser un requisito explícito y verificable del cliente.
- El ajuste `preferred_source_format` da una salida sin coste si la compatibilidad de Windows resulta peor de lo previsto.
- Los datos técnicos viajan en la propia respuesta de audio, así que la honestidad de D-37 no cuesta una petición extra.
- **(D-69)** Queda una definición operativa y comprobable de "asset canónico" —esencia intacta, contenedor negociable— que separa limpiamente almacenamiento de entrega y elimina la ambigüedad que bloqueaba §4.5.
- **(D-70)** Melora no se ata a un códec de origen por intuición; la decisión se toma con medidas, y hasta entonces se conserva el mejor stream nativo disponible, que es la opción que no destruye información.
- **(D-71)** Una instancia sin ninguna credencial de YouTube Music es un despliegue de primera clase, no un modo degradado; eso reduce a la vez la superficie de secretos y el riesgo legal y operativo de depender de una cuenta ajena.
- **(D-72)** El ahorro de datos existe donde importa sin contaminar la pool con variantes permanentes.

### Negative / trade-offs
- **La decisión depende de una verificación en dispositivo que aún no se ha hecho** (§10). Si Windows resulta peor de lo previsto, hay que activar la salida del §3 y asumir Opus→AAC o pool AAC.
- La primera reproducción de un perfil reducido tiene latencia perceptible.
- El carril `transcode` añade un mecanismo de prioridad y un presupuesto de CPU que hay que vigilar; mal calibrado, degrada la reproducción o la cola de descargas.
- El remux por seekability (§4.5) reinterpreta D-39 y puede producir hashes distintos para el mismo origen, con duplicados de bytes ocasionales. **Con D-69 esto pasa de ser un riesgo a ser una consecuencia aceptada y documentada (§4.6.2): el hash deja de poder usarse como identidad de pista, papel que nunca debió tener.**
- Guardar las capacidades del dispositivo en la sesión añade un campo que hay que mantener al día cuando el cliente cambia de motor.
- Sin *pacing*, un usuario que salta mucho desperdicia ancho de banda de subida del servidor.
- Renunciar a HLS cierra la puerta a calidad adaptativa automática; si algún día hubiera fuentes de bitrate alto y redes malas, habría que revisarlo.
- **(D-70)** Mantener `auto` como valor de fábrica implica que la pool inicial puede ser más heterogénea de lo que sería con una preferencia fija, y que la decisión sigue pendiente de una tarea de medición que alguien tiene que ejecutar.
- **(D-71)** Sin Premium, el techo real de calidad es ~128 kbps para todo el catálogo; es honesto pero modesto, y la UI tendrá que decirlo sin adornos.
- **(D-72)** Que la opción de calidad aparezca en Android y pueda no aparecer en Windows introduce una diferencia visible entre plataformas que hay que explicar en la UI y en la documentación.

---

## 10. Verificación obligatoria antes de pasar a `Accepted`

D-39 pide comprobar la compatibilidad real, y **D-70 convierte esa verificación en la condición explícita para elegir formato de origen**. Esta es la lista mínima; mientras no se ejecute, §2.1 y §2.2 siguen siendo **[ALTA CONFIANZA]** y **[SUPOSICIÓN]**, no hechos.

| # | Prueba | Plataforma | Qué invalida si falla |
|---|---|---|---|
| V1 | Reproducir un `.webm`/Opus de la pool de principio a fin | Android, varias versiones y fabricantes | §2.1 y, con ello, la ausencia de `compat_aac`. **Entrada de D-70** |
| V2 | Seek hacia delante y hacia atrás sobre ese mismo fichero por HTTP `Range` | Android | §4.5 y el diagnóstico de seekability |
| V3 | Lo mismo en una instalación de Windows **sin** "Web Media Extensions" (edición N o paquete desinstalado) | Windows | §2.2 y el requisito R-C1; dispararía la salida del §3. **Es la prueba decisiva de D-70** |
| V4 | Reproducir un `.m4a`/AAC de la pool con seek | Android y Windows | La opción de refugio `preferred_source_format = aac`. **Entrada de D-70** |
| V5 | Comprobar sobre ficheros reales producidos por la versión fijada de yt-dlp si hay `moov` al final o falta de `Cues` | Servidor | La necesidad y el alcance del remux de §4.5 |
| V6 | Medir el tiempo de transcodificación de una pista de 4 min a Opus 64 kbps en el hardware objetivo más débil | Servidor (incluido ARM64) | El límite de 20 s de §5.3 y la concurrencia de §6.3 |
| V7 | Reconexión a mitad de pista tras corte de red, con reintento de `Range` y con ticket caducado | Android y Windows | R-C3 y la regla de refresco de ticket de §5.2 |
| V8 | Verificar que cerrar sesión corta la reproducción en curso | Android y Windows | La ligadura `sid` de ADR-0006 §9.2 |
| V9 | Ejecutar el ciclo completo (buscar → adquirir → reproducir) en una instancia **sin ninguna credencial de YouTube Music configurada** | Servidor | El baseline obligatorio de **D-71**. Si falla, el producto estaría exigiendo Premium de facto |
| V10 | Comprobar que un remux de ingesta preserva códec, muestras, duración y metadatos técnicos, y que el fichero resultante es seekable | Servidor | La definición de asset canónico de **D-69** (§4.6.1) y la regla de hash sobre fichero publicado (§4.6.2) |

**Condición de cierre de D-70:** V1, V3 y V4 ejecutadas en hardware real, con resultado documentado. Solo entonces el owner fija `preferred_source_format`, aplicando el criterio del §4.4.1 (calidad y eficiencia si empatan; compatibilidad si no).

---

## 11. Qué queda abierto

1. ~~**Confirmación del owner sobre la interpretación de D-39 en §4.5**~~ → **RESUELTO por D-69 (2026-09-12).** Se admite el remux sin recodificar; se descarta la lectura literalista de "bytes originales intactos". Desarrollo en §4.5 y §4.6.
2. **Motor de reproducción definitivo en cada plataforma** y su validación (§10). Decisión del cliente; este ADR solo fija el contrato R-C1…R-C4.
3. **Valores finales**: presupuesto y caducidad de la caché (§6.2), concurrencia del carril (§6.3), límite de espera de 20 s (§5.3) y bitrates exactos de `medium`/`low`/`data_saver` (§4.3), a calibrar con las medidas de V6 y con escucha real.
4. ~~**Comportamiento en datos móviles**~~ → **RESUELTO por D-72 (2026-09-12)**, §4.7. Queda como detalle de cliente, no de arquitectura, si el cambio de red conmuta el perfil a mitad de pista o solo en la siguiente pista.
5. **Normalización de volumen / ReplayGain, gapless y crossfade**: no aparecen en ninguna decisión aprobada. **No se diseñan ni se insinúan** hasta que el owner los pida.
6. **`preferred_source_format` por defecto** → **ABIERTO POR DECISIÓN EXPRESA (D-70).** La propuesta previa de este ADR (`opus` por calidad) **queda anulada**; no se elige códec de origen hasta ejecutar V1, V3 y V4. Valor de fábrica entretanto: `auto` = mejor stream nativo disponible, sin conversión con pérdida (§4.4.1).
7. ~~**Credenciales Premium de instancia** para obtener ~256 kbps~~ → **RESUELTO por D-71 (2026-09-12)**: capacidad opcional, nunca requisito; baseline anónimo/normal obligatorio (§1 punto 4, §7 punto 8). Queda como residuo de integración (no de arquitectura) **cómo se obtiene y renueva materialmente esa sesión** y qué avisos legales acompañan su configuración en Administración.
8. **Exportación o descarga del fichero por parte del usuario**: fuera de alcance; D-04 deja lo offline fuera de v1 y nada lo autoriza.
9. **Detección de red medida en cada plataforma** (D-72): es trabajo de cliente. Este ADR solo garantiza que el servidor puede servir cualquier perfil bajo demanda sin estado adicional.

---

## Validation / revisit trigger

Se revisa esta decisión si:

- cualquier prueba del §10 falla, en particular V3 (Windows sin Web Media Extensions), que obligaría a activar `compat_aac` o a cambiar el formato de origen;
- se añade una plataforma (Linux, macOS, iOS, TV, previstas por D-07) cuyo motor no cumpla R-C1, lo que reintroduciría transcodificación por compatibilidad;
- aparece una fuente lossless (hoy imposible con YouTube Music, `youtube-music.md` §3.1), que cambiaría los perfiles y probablemente justificaría calidad adaptativa;
- la medición muestra que el carril de transcodificación satura el nodo objetivo, lo que llevaría a transcodificar en ingesta o a separar el proceso, como ya anticipa el *revisit trigger* de ADR-0003;
- la caché de transcodificación resulta inútil en la práctica (tasa de acierto baja), lo que la convertiría en complejidad sin retorno y justificaría transcodificar siempre en caliente;
- se detecta que los tickets de audio se comparten en la práctica, lo que obligaría a acortar el TTL de 6 h de ADR-0006 §9.3 y a revisar §5.2;
- **V1/V3/V4 se ejecutan**: ese es el momento de cerrar D-70 y de reescribir §4.4.1 con una preferencia fija y justificada;
- **se propusiera usar el hash de contenido como criterio de deduplicación de catálogo**, lo que chocaría de frente con D-69 y §4.6.2 y exigiría un ADR nuevo;
- **se propusiera condicionar cualquier función a la existencia de credenciales Premium**, lo que violaría D-71 y exigiría revisar el baseline del producto.
