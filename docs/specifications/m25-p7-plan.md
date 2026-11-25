# M25 · P7 — Copia nocturna, retención y API de administración: plan de ejecución

Fecha: 2026-11-23 · Estado: **vivo** (se cierra al aprobar P7)

Este documento es la traza de las decisiones de P7 y de las trampas que hay que evitar. **No es el material de
lectura de los encargos**: los encargos llevan los hechos dentro, porque leer consume presupuesto de turnos
(`.claude/rules/agent-boundaries.md`). Aquí queda el *por qué*, que es lo que hay que poder auditar después.

## 1. Lo que ya estaba decidido antes de P7 (no se vuelve a decidir)

De ADR-0044, decisión 1 y 2:

- **La pasada la programa y la ejecuta `api`**, en su propio bucle periódico (donde ya vive `run_periodic_flush`),
  **no** el *scheduler* del worker (clave 3). Razón medida: el worker no monta `artwork` y monta `instance` en sólo
  lectura.
- **Exclusión entre réplicas con la clave 15** de advisory lock, **de sesión** y no bloqueante
  (`pg_try_advisory_lock`). Si otra réplica la tiene, el turno se salta.
- **Una copia es buena si y sólo si** está en un directorio sin sufijo `.partial` **y** su `manifest.json` valida.
- **Una copia que falla a mitad no sustituye a la anterior**: se queda en `.partial` y la siguiente pasada la
  descarta. «Última copia» muestra **la última buena**, nunca el último intento.
- **Un fallo deja marca persistente** en Administración, no un aviso que se va (regla 3 de `ui-feedback.md`).

Del owner, en este milestone:

- **D-391:** la copia **enlaza el audio que no cambió** en vez de duplicarlo, y la comparación **no puede releer
  todos los ficheros cada noche**.
- **D-392:** se guardan **7 copias diarias**, y el borrado de la más antigua tiene que ser seguro con enlaces.

## 2. Decisiones que toma P7, dichas como propias

### 2.1 La clave 15 la comparten la nocturna y «Back up now» — **decisión del orquestador**

ADR-0044 sólo fija la clave para la nocturna. Que el botón del administrador use **la misma** es decisión mía, y el
motivo es que **son la misma pasada**: dos copias simultáneas competirían por el diario (que tiene un solo escritor),
por el destino y por el disco, sin que ninguna de las dos fuera mejor. Consecuencia que hay que implementar
explícitamente: **el botón necesita una respuesta definida cuando la clave está ocupada** — no puede quedarse
colgado ni mentir diciendo que ha empezado. Responde «ya hay una copia en curso», que además es lo que la pantalla
de P8 tiene que poder dibujar sin que parezca un fallo.

### 2.2 La marca de fallo vive en un **fichero del volumen `instance`**, no en la base — **decisión del orquestador**

Y por eso **P7 no lleva migración**. Tres razones, las tres por descarte de la alternativa:

1. **Una restauración la rebobinaría.** Todo lo que vive en la base viaja en el volcado, y `melora restore` **no
   reinstala el volumen `instance`** (medido en P5). Una marca en la base diría, después de restaurar, lo que era
   verdad el día del volcado.
2. **No se podría escribir justo cuando importa.** Si lo que ha fallado es la base, una marca en la base falla con
   ella. Lo mismo vale para `/backups`: si el destino es lo que falla, la marca no puede vivir allí.
3. **`audit_event` se purga.** El worker lo purga cada `audit_purge_interval_seconds`, así que no es «persistente»
   en el sentido que pide la regla. Una fila de auditoría está bien como **registro adicional**, no como fuente de
   verdad de la pantalla.

Ventaja de paso, nada menor: evita que entre una **decimocuarta** migración en la base del owner y evita otra
batería completa de 2 h 20.

**Forma de la marca, que es donde está la trampa.** Si sólo se escribe en un `except`, un proceso **matado** deja un
`.partial` y ninguna marca: el fallo más feo es justo el que no se registraría. Así que se escribe **«intento
empezado en T» antes de la pasada**, y se considera resuelto sólo cuando existe una copia buena **posterior a T**.
Con eso, «Última copia» y «¿toca una copia?» se derivan del listado del directorio más ese fichero, y las dos cosas
sobreviven a un reinicio. Y al revés: **que falle escribir la marca no puede enmascarar el error real ni convertir
una copia buena en fallida** — es el mismo defecto que ya corregí en el marcador de purgado pendiente
(`76aaf0e1`), y se escribe aquí para no repetirlo por tercera vez.

## 3. Las trampas, una por una

| # | Trampa | Qué hay que hacer |
|---|---|---|
| T1 | **El enlace puede fallar en el destino.** El prototipo dice «external disk» y la medición de un *bind* a disco externo **sigue sin hacer**. `os.link` puede no estar soportado ahí | Caída atrás **por fichero** a copia real, no fallo de la copia entera |
| T2 | **De dónde se enlaza, y qué es «el mismo fichero»** | **CERRADO, medido 2026-11-23.** Enlazar sólo desde **la última copia buena**, y la identidad es **la ruta sola**: el layout de medios está **direccionado por contenido** (`acquisition/publication.py::_destination_path(media_root, content_sha256, container)`), así que el contenido de una ruta **no puede cambiar** — si cambia el contenido, cambia la ruta. `artwork/**/original.*` va por hash igual. Consecuencia que D-391 exigía: **la comparación no relee ningún fichero**, le basta `os.stat` de la ruta en la copia anterior. **Los avatares quedan fuera del enlazado**: no hay ningún escritor de avatares en `src` y el directorio está **vacío** hoy, así que su regla de identidad es desconocida; se copian de verdad. Coste de dejarlos fuera: cero, porque son 0 de los 957 MB (media 830 MB, artwork 127 MB) |
| T3 | **Plataforma.** Las unitarias en NTFS prueban la lógica, no el comportamiento | Medir recuentos de enlaces y purgado **en el contenedor Linux sobre el volumen real** |
| T4 | **Un purgado a medias puede pasar por bueno.** La definición de copia buena (sin `.partial` + manifiesto válido) la cumple un directorio al que ya le faltan ficheros | **Renombrar primero** a un sufijo descartable y **borrar después** |
| T5 | **Orden del purgado** | Purgar **sólo después** de finalizar la copia nueva, y contar hacia las 7 **sólo copias buenas** |
| T6 | **Los tamaños mentirían.** Con los ficheros enlazados, sumar por copia da ~7× la realidad | Deduplicar **por inodo** para la cifra de disco (afecta al segmento «Copias» de P8) |
| T7 | **Los enlaces son la parte segura del borrado** | `unlink` sobre un enlace sólo baja el contador; el dato sobrevive mientras quede otro enlace. Es lo que hace que D-392 sea seguro, y conviene decirlo en el código para que nadie lo «arregle» |

## 4. Reparto en encargos (una pieza por encargo)

Partido **por ficheros**, no por temas, que es lo que evita colisiones:

| Lote | Piezas | Ficheros |
|---|---|---|
| 1 (paralelo) | ayudante de la clave 15 · copiador que enlaza · retención | `data/advisory_lock.py` · el copiador · fichero nuevo |
| 2 | el ejecutor de la pasada (clave → `create_database_backup` entera → purgado → marca) | `backup/` |
| 3 (secuencial) | enganche del programador, y después la API de administración (que además asoma el marcador de purgado pendiente) | los dos tocan `app.py` |

Las pruebas de **integración** son piezas aparte de `test-verifier`, después del código. `pg_dump` **no está en esta
máquina**, así que la prueba de dos copias consecutivas de punta a punta va por la vía del contenedor desechable
—nunca contra `melora` ni `melora_ci`—, que es la que ya se usó para medir la restauración real.

## 4 bis. Residuos abiertos tras las puertas de P7 (2026-11-23)

1. ~~**Dos protecciones nuevas no están comprobadas en esta máquina.**~~ **CERRADO, medido por el orquestador el
   2026-11-23.** Las pruebas del enlace simbólico intermedio y del modo flojo heredado son `posix_only` y **se
   omiten en Windows**, así que eran código que compila y nada más. Ejecutadas de verdad en Linux por la vía de la
   medición 35 de P2c: **48 pasan** en el contenedor, frente a 46 con 2 omitidas aquí. La receta, para repetirla:

   ```
   docker compose run --rm --no-deps \
     -v ".../src/melora:/app/.venv/lib/python3.12/site-packages/melora:ro" \
     -v ".../tests:/app/tests:ro" --entrypoint bash api \
     -c "pip install --quiet --target /tmp/pt pytest pytest-asyncio; cd /app && \
         PYTHONPATH=/tmp/pt /app/.venv/bin/python -m pytest <rutas> -q -p no:cacheprovider"
   ```

   Hace falta montar `src` **sobre el paquete instalado** porque la imagen no trae el árbol: `/app` sólo tiene
   `README.md` y `pyproject.toml`, el paquete vive en `site-packages` y el Python es **3.12.16**. El `pip` que
   funciona es el **del sistema** (`/usr/local/bin/pip`), no el del entorno virtual, que no lo trae. En Git Bash
   hay que poner `MSYS_NO_PATHCONV=1` o las rutas de `-v` se mangan.

   **La regla general:** una prueba con `skipif` de Windows no es protección hasta que se ejecuta donde no se
   salta, y ahora hay una receta escrita para no volver a dejarlo en el aire.
2. **Las copias con nombre futuro ya no cuentan como buenas, y por eso tampoco se borran.** Es la dirección segura
   —una copia que no entendemos no se destruye—, pero significa que si el reloj estuvo adelantado más de la holgura,
   esos directorios **se acumulan** hasta que alguien los retire a mano. La API de administración debería **asomar
   que existen copias que no cuentan**, porque si no el owner ve «7 copias» y tiene el disco lleno de otra cosa.
3. **La pasada saltada por cerrojo ocupado es indistinguible de «todo bien»** para quien vigile. El programador y la
   marca de fallo tienen que alarmar por **«no hay copia buena más nueva que N horas»**, no sólo por pasadas
   fallidas: si alguna vez quedara un tenedor de la clave 15 colgado, el owner se quedaría sin copias **sin que
   nada falle a la vista**.
4. **La retención no es cancelable.** El borrado corre en un hilo que la cancelación no interrumpe, y el cerrojo se
   suelta antes de que termine. El daño está acotado —lo que se borra ya está renombrado a descartable—, pero una
   pasada nueva puede entrar y tropezar con el mismo directorio. La copia de ficheros ya resolvió esto con una
   espera explícita; aquí falta o falta decir por qué no hace falta.
5. **`files.bytes` del manifiesto cuenta bytes lógicos, no ocupación en disco.** Con enlaces, sumar por copia da
   ~7× la realidad. Quien lea el manifiesto para estimar espacio se equivocará, y la cifra de disco de la pantalla
   de P8 tiene que deduplicar por inodo.

## 4 ter. Precisiones que las puertas obligaron a escribir (2026-11-23)

1. **La autorreparación recuperada es SÓLO de tamaño, y mi mensaje de commit decía de más.** Antes del enlazado,
   releer el almacén cada noche reparaba **cualquier** divergencia en 7 días. La comparación de tamaños devuelve
   esa ventana **sólo para las divergencias de tamaño**: una corrupción **del mismo tamaño** en la copia anterior
   se hereda por la cadena de enlaces **para siempre**, y `stat` no puede verla. Está dicho con honestidad en el
   docstring del módulo; lo que estaba mal era mi frase «arreglado, así que D-391 se sigue cumpliendo». Lo correcto
   es «mitigado para divergencias de tamaño». Una verificación por hash a posteriori es posible **gratis**, porque
   la ruta contiene el hash del contenido, y es **pieza aparte**.
2. **El formato de fecha del manifiesto está duplicado y ninguna prueba ata los dos extremos.** La retención define
   su propio literal y el productor real (`database_dump._iso`) tiene el suyo. **Medido: hoy coinciden.** Pero las
   pruebas construyen la cadena **a mano**, así que **ninguna pasa un manifiesto del escritor real por la
   retención**: si ese formato derivara (un `isoformat()`, microsegundos, `+00:00`), **ninguna copia volvería a
   contar** —sin rotación, sin fuente de enlace, sin aviso— y la batería seguiría **verde**. Es exactamente la
   trampa de «pruebas con formas reales». Hay que exportar el formato desde donde se produce, como ya se hace con
   el de los nombres, **y** pasar un producto del escritor real por la retención en una prueba.
3. **Hay tres tolerancias de reloj y dos son el mismo fenómeno con valores que se contradicen en un factor 12**:
   5 min (marca de agua), 1 h (nombre futuro) y 2 s (cuadre entre manifiesto y nombre). Cada comentario justifica
   la suya como «lo normal». O se unifican las dos del desfase de NTP, o cada una dice por qué difiere de la otra.
4. **Una copia puede dejar de contar por seis motivos y ninguno se registra.** Antes eran dos. Si el `instance_id`
   no cuadra con el directorio —por ejemplo porque el owner consolidó copias en otra carpeta— o falta el volcado,
   la copia **no cuenta y tampoco se borra**: la rotación se para **sin ningún aviso** y los directorios se
   acumulan. Hace falta registrar el nombre y el motivo.
5. **No existe ningún procedimiento escrito de restauración**, y ahora la validación **rechaza** una copia
   renombrada (`20261123T030000Z (1)`, `copia-antes-de-migrar`). El mensaje de error sí dice el formato exigido, así
   que es autoexplicativo, pero el camino es el del operador en un desastre: el procedimiento tiene que decir
   **que no se renombre la copia**, y el mensaje, que si la renombró le devuelva su nombre.

## 4 quater. La marca de fallo y el programador: estados, resolución y guardas (2026-11-23)

Escrito **antes** de encargar las piezas, y el motivo es el defecto que se repitió tres veces el 2026-11-23: **el
código nombraba menos estados que el problema**, así que cada arreglo abría el hueco siguiente. Aquí van nombrados
todos antes de que exista una línea.

### 4 quater.1 Donde se escribe la marca — **decisión del orquestador**

**Dentro de la clave 15, ya tomada, justo antes de `create_backup`.** No en el programador ni en el endpoint. El
motivo es exacto: si la escribiera quien *pide* la pasada, un turno **saltado por cerrojo ocupado** (otra réplica, o
el botón pulsado durante la nocturna) adelantaría `T` **más allá de la copia que está en curso**, y esa copia —buena
y recién hecha— ya no resolvería la marca. Quedaría un fallo falso **permanente**.

### 4 quater.2 Cuándo se considera resuelta — **decisión del orquestador, medida**

Resuelta cuando existe una copia buena cuyo instante es `>= T - MANIFEST_NAME_TOLERANCE`.

- **Se compara contra el nombre del directorio**, que es el `started_at`, porque la copia de *este* intento nace
  después de `T` por construcción; y porque es el instante que `_good_backup_order_key` ya parsea.
- **La tolerancia es necesaria y es la que ya existe.** Medido hoy: `TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"` y
  `MANIFEST_INSTANT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"` **truncan los dos a segundos enteros**, así que el nombre de la
  copia puede quedar hasta 1 s **por debajo** de una `T` con microsegundos. Se reutiliza
  `MANIFEST_NAME_TOLERANCE = 2 s`: **no se añade una cuarta tolerancia de reloj** al proyecto, que ya tiene tres
  contradictorias anotadas en §4 bis.

### 4 quater.3 Los estados, nombrados

| Estado | Cómo se reconoce | Por qué está en la lista |
|---|---|---|
| `not_configured` | no hay contraseña de copia | **no es un fallo**; nunca ha corrido nada |
| `never_run` | sin marca y sin copia buena | distinto de `failed`: no hay nada que haya fallado |
| `in_progress` | marca presente **y la clave 15 tomada** | sin esto, una pasada de minutos se vería como `failed` — es la regla 4 de `ui-feedback.md`: *una espera nunca se parece a un fallo* |
| `failed` | marca presente, clave **libre**, sin copia buena desde `T` | el único que alarma |
| `ok` | copia buena `>= T - tolerancia`; o copia buena **sin marca** | el «sin marca» cubre las copias anteriores a este despliegue |
| `mark_unreadable` | la marca existe y no se puede leer o parsear | **nunca se degrada a `ok` en silencio**; es la lección de `76aaf0e1` |
| `mark_in_future` | `T` más allá de `FUTURE_CLOCK_SLACK` | un reloj adelantado no puede fabricar un `ok` eterno |

`in_progress` **no se puede derivar del fichero solo**, así que el lector de estado consulta `pg_locks` para la
clave 15 (lectura pura; **no** `pg_try_advisory_lock`, que la tomaría). Es correcto entre réplicas, que es lo que
una bandera en memoria no es.

Un `retention_error` **no es un estado de la marca**: la copia está hecha y es buena. Vive en el resultado de la
pasada y se asoma aparte. Consecuencia aceptada: el lector derivado del disco **no lo ve**.

### 4 quater.4 Dos guardas que las mediciones de hoy obligan a añadir

1. **La pasada se niega si hay una restauración en curso.** Medido: `api` comprueba la compuerta **sólo al
   arrancar** (`_require_open_restore_gate` en el `lifespan`), y `melora restore` **no toma la clave 15**. O sea que
   una restauración empezada con `api` ya en marcha no detiene la nocturna, y volcaría una base **a medio
   restaurar** — que pasaría por «buena», se convertiría en **origen del enlazado** y **desalojaría una copia
   real**. La guarda va en `run_backup_pass`, dentro de la clave y antes de volcar, con estado propio
   (`SKIPPED_RESTORE_PENDING`), para que proteja también al botón. Se lee con `os.path.lexists`, como los otros tres
   lectores del marcador.
2. **El barrido de `.partial` no existe en `src`.** Los dos docstrings lo anuncian como «otra pieza» y esa pieza no
   se escribió: hoy un `.partial` de una copia muerta se queda ahí para siempre. Es una **cuarta pieza** y va bajo
   la clave 15.

## 4 quinquies. El contrato HTTP de la API de administración — **decisión del orquestador** (2026-11-23)

Escrito **antes** de implementar porque **P8 lo parsea**: si el cliente nace contra una forma inventada, el coste no
es el endpoint, es la pantalla. Todo sale de precedentes ya medidos en el repositorio, no de gusto propio.

### 4 quinquies.1 Leer el estado

`GET /api/v1/admin/status/backup` · permiso **`Permission.SERVER_STATUS_READ`** · `include_in_schema=False`.

**Hermano exacto de `/api/v1/admin/status/security-journal`**, que ya existe en `routes/admin_status.py` con ese
mismo permiso, y por el mismo motivo que su docstring explica: esto **no** va en `/healthz`, que es público y lo
sondea el HEALTHCHECK de Docker cada 10 s.

- **200** con el cuerpo derivado del disco: `state` (uno de los **siete** de §4 quater.3, literal), `last_backup_at`,
  `attempt_started_at`, `retained_count`, **`not_counted`** (los directorios que **no** cuentan como copia buena,
  cada uno con su nombre y su etiqueta de motivo — resuelve el residuo 4 de §4 bis, donde la rotación se paraba
  **sin ningún aviso**) y **`lastfm_purge_pending`**, que asoma el marcador de P6 (deuda de §5: sin esto el owner no
  se entera de que tiene un borrado obligado por los ToS del proveedor pendiente).
- **503** `backup_status_unavailable` con `Retry-After`, si no se puede leer el directorio. Es la forma que ya usan
  las otras dos rutas de ese fichero, incluido **registrar sólo la clase de la excepción** porque el mensaje puede
  llevar rutas.
- **Ninguna ruta absoluta en el cuerpo.** Nombres de directorio sí (el operador los necesita para actuar); rutas
  del host, no.

### 4 quinquies.2 «Back up now»

`POST /api/v1/admin/backups` · permiso **`Permission.SERVER_MAINTENANCE_RUN`** (ya existe en
`identity/permissions.py`; es una acción, no una lectura).

**Asíncrono: 202 Accepted**, y el cliente **sondea** la ruta de estado. **Decisión mía, y el motivo es medido:** la
pasada dura minutos (el volcado de la base es la parte no medida; los 957 MB de ficheros son sólo 3,10 s), así que
una petición sostenida se la comería cualquier proxy o temporizador intermedio y el owner vería un fallo donde hubo
un éxito — lo que `ui-feedback.md` regla 4 prohíbe. Y el estado ya es consultable de forma fiable, así que el
sondeo no inventa nada.

Las tres negativas van en **409**, con un `code` que P8 distingue, siguiendo el precedente `merge.busy` de
`admin_catalog_duplicates.py`:

| Caso | `code` | Por qué |
|---|---|---|
| la clave 15 está ocupada | `backup.busy` | §2.1 lo exigía explícitamente: el botón **no puede colgarse ni mentir diciendo que ha empezado** |
| hay `restore-pending` | `backup.restore_pending` | guarda de §4 quater.4; volcar una base a medio restaurar produciría una copia «buena» falsa |
| no hay contraseña de copia | `backup.not_configured` | el owner tiene que añadir `MELORA_BACKUP_*` a su `.env` (ADR-0044); es trabajo suyo y la pantalla tiene que decirlo |

**Que las tres sean 409 y no un 503 para la última es decisión mía**, y el motivo es el parser: las tres son «el
servidor se niega, **no ha cambiado nada**, y la pantalla tiene que decir por qué». Una sola familia de respuesta
significa un solo camino en P8. El matiz que acepto al hacerlo: `backup.not_configured` **no se arregla
esperando**, así que P8 **no debe** ofrecer «reintentar» para ése, y eso va dicho en la ficha de P8.

### 4 quinquies.3 El contrato REAL, corregido tras implementar (2026-11-25)

**Escribí tres negativas y la implementación tiene seis respuestas.** Lo corrijo aquí porque este documento existe
para que **P8 lo parsee**, y una especificación que se queda corta es peor que no tenerla: la pantalla nacería sin
esas ramas. La revisión lo señaló como deriva y tenía razón.

| situación | HTTP | `code` | ¿puede la pantalla ofrecer «reintentar»? |
|---|---|---|---|
| la pasada arranca | **202** | — (`status: started` + `started_at`) | no hace falta: se sondea el estado |
| la clave 15 está ocupada | **409** | `backup.busy` | **sí**, cuando termine la otra |
| hay una restauración en curso | **409** | `backup.restore_pending` | **sí**, cuando termine |
| no hay contraseña de copia | **409** | `backup.not_configured` | **no**: no se arregla esperando |
| **no se pudo comprobar** el marcador de restauración | **503** | `backup.restore_unverifiable` | **no**: hay que arreglar el volumen |
| la pasada **falla** dentro de la ventana | **500** | `backup.failed` | **no** con el mismo botón: hay que mirar por qué |

**Por qué las dos últimas no son 409**, y es la corrección a mi propio criterio: un 409 significa «conflicto con
algo que puedes esperar». En esas dos **no hay nada que esperar** — el servidor no puede leer su volumen, o se
intentó y falló. Meterlas en 409 habría hecho que la pantalla ofreciera un botón inútil.

**Y `backup.restore_unverifiable` existe porque antes ese caso se etiquetaba como `backup.restore_pending`**, o sea
que mandaba al operador a buscar una restauración que no existe mientras el problema eran los permisos del volumen.
Es el mismo defecto que la señal `S1_MARKER_UNVERIFIABLE` corrigió en la compuerta de arranque.

> **CORRECCIÓN (2026-11-25, tras la ronda 16). Esta tabla describe el comportamiento ANTERIOR en dos puntos, y uno
> de ellos es un BLOQUEO abierto. No se lea como la realidad hasta que diga lo contrario.**
>
> 1. **Donde dice «la última copia BUENA», el código mide ya contra el último INTENTO** (en concreto, el más
>    reciente de la marca de intento y la última copia buena). Es la decisión del owner de D-397, y la tabla se
>    quedó atrás.
> 2. **Y la «decisión que conviene no volver a razonar» nº 1 de abajo dice lo contrario de lo que hace el código.**
>    Decía —y decía bien— que *una referencia con fecha futura no puede bloquear más de un intervalo, porque
>    dejaría al owner sin botón para siempre*. En la ronda 15 **yo pedí que el plazo dijera la verdad** y eso quitó
>    el recorte que implementaba esa decisión: ahora una referencia futura devuelve «no comprobable», y **el único
>    que puede arreglar la marca es una pasada, que es justo lo que la ruta se niega a arrancar**. Bucle.
>
>    **Con la nocturna encendida se cura en ≤24 h. Con la nocturna apagada NO SE CURA**, y el `README.md` promete
>    literalmente lo contrario: *«Ponerla a `false` desactiva sólo la copia automática; el botón de copia manual
>    sigue funcionando»*.
>
>    **Mi instrucción causó la regresión**, y la lección es que las dos cosas no eran incompatibles: dentro de la
>    tolerancia el plazo debe ser **el real** (que es lo que yo pedí), y **más allá** de la tolerancia la referencia
>    es **basura**. Pedí una de las dos mitades y me llevé la otra por delante.
>
>    **Y de las dos salidas que escribí aquí, una no vale, así que no son dos.** Escribí «se acota o se usa la
>    otra» como si fueran alternativas equivalentes; **el recorte no termina**. El plazo se recalcula en cada
>    petición, así que una marca diez días adelantada da «espera 1 h» **otra vez en cada pulsación, para siempre**,
>    y encima con un `Retry-After` que miente. Era el mismo bloqueo permanente del `min(...)` original, sólo mejor
>    disimulado. **La única salida que termina es descartar la referencia basura y usar la otra**, porque entonces
>    la pulsación se acepta, la pasada reescribe la marca y el sistema vuelve a un estado sano.
>
>    Corolario para la prueba de entrega: **dos pulsaciones con la nocturna apagada** — la primera se acepta, la
>    segunda da 409 con el plazo real. Una prueba que sólo compruebe `Retry-After ≤ 1 h` **pasa con el diseño
>    roto**, que es exactamente cómo esto se colaría otra vez.
>
> También falta en la tabla el **503 `unavailable`** por base caída **al comprobar el intervalo**, y la consecuencia
> escrita de D-397 de que **tras un fallo ya no se reintenta de inmediato**.

**Añadido por D-397 el 2026-11-25 y REESCRITO el mismo día** tras la ronda 16, que cambió tres de estas filas. Lo que
sigue describe **el código**, no la intención:

| situación | HTTP | `code` | ¿puede la pantalla ofrecer «reintentar»? |
|---|---|---|---|
| el último **intento** (marca) tiene menos de 1 h | **409** | `backup.too_recent` | **sí, más tarde**: `retry_after_s`, `next_allowed_at` y la cabecera `Retry-After`. El texto dice que **el intento pudo no dejar ninguna copia** |
| la última **copia buena** tiene menos de 1 h y la marca no acota más | **409** | `backup.too_recent` | **sí, más tarde**: igual, con el texto que habla de la copia |
| **fallo de E/S** al leer la marca | **503** | `backup.interval_unverifiable` | **no**: hay que arreglar el **volumen de instancia**, que es el que el texto nombra |
| el lector de la **copia buena** falla **y** no queda marca utilizable | **503** | `backup.interval_unverifiable` | **no**: hay que arreglar el **volumen de copias** |
| **base caída** al leer la copia buena, sin marca utilizable | **503** | `unavailable` | **sí**: es transitorio |
| **no se pudo escribir la marca** del intento (camino manual) | **503** | `backup.attempt_mark_unwritable` | **no**: el volumen de instancia no acepta escrituras. **No se volca nada**, así que no deja `.partial` |
| un **DIRECTORIO** ocupa el nombre de la marca | **503** | `backup.interval_unverifiable`, con detalle propio | **no**: lo retira el operador. **En POSIX** es el único cuyo **nombre** no puede sustituir ninguna pasada ni con el volumen sano — `os.replace` no reemplaza un directorio. No se volca nada. (En Windows un **enlace** a directorio hace lo mismo, medido; el despliegue es Linux) |
| no se pudo escribir el **apunte** de auditoría | **503** | `unavailable` | **sí**: es transitorio |

**Y lo que esta tabla ya NO dice, porque el código tampoco:** una marca con **fecha futura** o con **contenido
basura** ya **no** da 503. Se **descarta** como referencia y la pulsación aceptada —cuya pasada reescribe la marca— es
la cura. El bloqueo máximo es **intervalo + holgura**, con la holgura compartida con el estado (`FUTURE_CLOCK_SLACK`),
no un umbral propio.

**CORRECCIÓN (2026-11-25, segunda revisión de la ronda 16).** Reescribí esta tabla para que describiera el código y
**unas horas después ya estaba atrás** (el mismo día, no al siguiente): el caso del **directorio** se añadió
después y no toqué la
tabla. Peor, dejó **dos frases falsas**, y las dos las había escrito yo creyendo que las estaba corrigiendo:

- *«una marca con contenido basura ya no da 503»* — un directorio **no es un fichero corriente**, o sea que antes
  entraba exactamente en «basura», y **hoy sí da 503**. La frase sólo vale para la basura **de contenido** (demasiado
  grande, sin zona, no es una fecha), y el directorio es una **tercera** clase.
- *«no saber es sólo el fallo de E/S»* (punto 2 de abajo) — también niega el directorio, y por un motivo distinto:
  ahí **sí** se sabe, lo que no se puede es arreglarlo escribiendo.

**La lección, que es la misma que me ha salido tres veces hoy:** corregir una afirmación en un sitio **no corrige sus
copias**. Reescribí la tabla, corregí la frase del `README`, corregí el mensaje de un commit — y la misma afirmación
seguía en pie en un docstring, en un comentario y aquí. *Al corregir una frase hay que buscar sus copias, no sólo el
sitio donde la vi.*

**Y una cosa que la revisión midió y es MÁS fuerte de lo que yo creía**, así que conviene no perderla: el arreglo del
texto del 409 no depende del truncado a segundos. **CORRECCIÓN sobre lo que yo mismo escribí aquí** (y es la segunda
vuelta del mismo párrafo, así que conviene leerla entera): escribí que el nombre del directorio sale de un reloj
**posterior** al volcado y que por tanto `copia − marca` llega hasta «+la duración del volcado». **Las dos cosas son
falsas, y lo medí**: `database_dump.py:513` toma `started = clock()` **antes** de conectar y de volcar, y `:533`
compone el nombre con **ese mismo** `started`, y el nombre final se deriva de él. O sea que **la duración del volcado
no entra nunca** en la diferencia.

Lo que separa la marca de ese reloj es el **prólogo** de la pasada, no «milisegundos» —eso es lo típico, no una cota—:
ahí dentro hay un vaciado del diario **contra la base** y un sondeo de la versión de `pg_dump` con **30 s** de plazo.
**Y da igual, que es lo importante**: un hueco mayor sólo hace la copia más **nueva**, y la comparación es de un solo
lado, así que sólo alarga el lado inofensivo.

La conclusión no cambia y de hecho queda **más** firme —la duración es **irrelevante**, no sólo inofensiva—, pero el
razonamiento era inventado, y era justo lo que el párrafo decía querer conservar.

**Lo que esto enseña, y es sobre mí:** el mecanismo me lo dio un informe de revisión y yo lo escribí en un documento
**como medido**, sin abrir el fichero. Mi propia regla dice que los informes de los agentes no se toman al pie de la
letra y que lo medido se separa de lo inferido; aquí verifiqué la **conclusión** y no el **mecanismo**, que es media
verificación. *Un hecho que llega en un informe ajeno no se escribe como medido hasta que uno lo mide.*

**Tres decisiones de esa pieza que conviene no volver a razonar:**

1. **Una referencia con fecha FUTURA no puede bloquear más de un intervalo.** Un nombre de directorio falso o un reloj
   adelantado dejarían al owner **sin botón para siempre**. **Y la forma importa**: se **descarta**, no se recorta. Un
   recorte se recalcula en cada petición, así que bloquearía igual de por vida, sólo con un `Retry-After` que miente.
2. **Si no se puede comprobar cuándo fue el último INTENTO, el botón NO arranca.** Si abriera la puerta, la
   protección desaparecería **justo cuando el disco va mal**, que es cuando más hace falta. **Pero el botón se niega
   por dos motivos distintos, y sólo uno es «no saber»:** el **fallo de E/S** (no se sabe, y lo cura el operador
   arreglando el volumen) y **un directorio ocupando el nombre** (ahí **sí** se sabe; lo que no se puede es
   arreglarlo escribiendo, porque `os.replace` no sustituye un directorio). Lo que **no** niega es la basura **de
   contenido**: no es una incógnita, es basura, y se descarta. Y la asimetría es deliberada —
   el fallo de la marca niega siempre, el de la copia buena sólo si no queda marca— porque **un intento fallido no
   deja copia buena**, así que la copia buena no acota los intentos.
3. **Se audita toda pulsación que pase el intervalo**, y el apunte va **antes** de arrancar: lo que se audita es
   **quién la pidió**. Carrera aceptada y dicha: dos pulsaciones simultáneas pueden dejar un apunte y luego recibir
   `backup.busy` — el apunte dice «la pidió», que es cierto.

   **CORRECCIÓN (2026-11-25, tras la revisión de la ronda 16).** Esta línea decía «sólo se auditan las pulsaciones
   **ACEPTADAS**», y **era yo el que estaba enunciando de más**: el apunte se escribe antes de arrancar, así que
   también quedan auditadas las que acaban en `backup.busy`, `backup.restore_pending`, el 503
   `backup.attempt_mark_unwritable` nuevo y el 500 `backup.failed`. La revisión lo señaló como contradicción entre
   el plan y el código, y **el que está mal es el plan**: la frase correcta es la de la propia justificación que
   venía a continuación —*lo que se audita es quién la pidió*—, y eso es verdad de una pulsación negada igual que de
   una aceptada. Las que **no** dejan apunte son las que se niegan **antes** del intervalo, que no han llegado a
   pedir nada. Corregir el código para auditar menos sería ir en contra del motivo por el que D-397 pidió el apunte.

### 4 quinquies.5 Retirar el aviso de purgado sin borrar datos (D-398, 2026-11-25)

`melora lastfm dismiss-purge-notice [--yes]`. **Sin `--yes` sólo explica** y sale con 0, igual que `purge-data`, así
que lo primero que se ejecuta es la lectura. **No abre la base** —hay una prueba que lo demuestra haciendo fallar la
conexión— y **no toca ningún dato** del proveedor.

**Lo que el comando dice y es la mitad de su valor:** retirar el aviso **NO cumple** la obligación de los ToS 9.3;
sólo deja constancia de que **el operador la ha evaluado**. Sin esa frase, el comando invitaría a cerrar el aviso
sin mirar — y entonces habríamos construido el silencio que el aviso existe para evitar.

**El rastro es un fichero del volumen de instancia** (`lastfm-purge-dismissals`), con los modismos de la marca de
agua: temporal, `O_EXCL`, **0600**, `fsync` del fichero y del directorio. **Acumula, acotado a 50 entradas**, porque
la pregunta que contesta no es «cuándo fue la última» sino **«cuántas veces se ha ido esto sin purgar»** — y
acotado porque este proyecto ya tiene un caso de una lista sin acotar que dejaba un fichero **ilegible para su
propio lector**.

**Honestidad sobre el «quién», que es deliberada:** en un contenedor el usuario del sistema es `root`, así que el
rastro **no identifica a una persona** y **lo dice**. **Fingir una identidad es peor que no tenerla.**

**CORRECCIÓN (D-399, 2026-11-25).** El párrafo anterior decía que el fichero *«acredita que alguien con acceso al
servidor lo retiró en ese instante»*, y eso **prometía de más**: exactamente ese alguien puede **editar o borrar
líneas a mano**, así que el fichero no acredita nada frente a su propio sospechoso. La cabecera del fichero ya está
rebajada a lo que cumple —una ayuda para el operador, no una prueba—, y **el rastro ya no es sólo el fichero**:

- Se escribe **además una fila en `audit_event`** (`lastfm.purge_notice.dismissed`, actor `system`), que **sí** queda
  fuera del alcance de quien sólo pueda escribir en el volumen de instancia.
- **La razón por la que yo había descartado esa fila era falsa, y la medí:** escribí que un valor nuevo de
  `AuditAction` obliga a migrar un `CHECK`; el único `CHECK` sobre una columna `action` está en `lastfm_love_queue`
  (`0045`), y **`audit_event.action` no tiene ninguno**. Descarté una opción por un coste inexistente, que es peor que
  no haberla considerado.
- **El fichero se queda**, porque funciona con la base caída. Y si la base no está disponible, **la retirada sigue
  adelante** con sólo el fichero y un aviso por `stderr`: nunca se niega quitar un aviso ya evaluado por un fallo
  ajeno.

**Orden, corregido tras la auditoría (2026-11-25).** La primera versión borraba el aviso y **luego** escribía el
rastro, con el argumento de no anotar una retirada que no ocurrió. El argumento era bueno y el orden **insuficiente**:
si el rastro fallaba, el aviso ya estaba borrado, **no quedaba nada** y el comando **salía con 0** prometiendo un
«registro del servidor» que la auditoría **verificó que no existe** —el registro va al `stdout` del propio proceso y
este comando se ejecuta en una orden de una sola vez, así que no llega al registro del contenedor—.

**El orden correcto tiene tres pasos, no dos:**

1. **preparar** el rastro (leer el historial, escribir y sincronizar un temporal) **ANTES** de borrar el aviso. Si
   esto falla, **no se retira nada**: el aviso se queda puesto, que es el lado seguro, y el comando sale **1**.
   *Preparar el temporal todavía no anota nada*, así que el argumento original se conserva intacto;
2. **borrar** el aviso;
3. **publicar** el rastro con `os.replace`, que es el paso que de verdad anota.

Con eso el camino «retirado sin rastro» se reduce a que falle **ese último `replace`**, y aun entonces el comando
sale con **3** —ni 0 ni 1— y el mensaje **ya no promete ningún registro**: dice que la retirada **no quedó anotada
en ningún sitio persistente** y que el operador lo apunte por su cuenta.

**Códigos de salida del comando:** **0** retirado con rastro (o no había aviso) · **1** no se retiró · **3**
retirado **sin** rastro.

**Y la advertencia que volvió al aviso.** La primera versión **quitó** del texto la frase «No lo borres a mano», así
que nada desaconsejaba ya el `rm` — y borrarlo a mano **no deja rastro ninguno**. O sea que la pieza mejoró el camino
bueno y **dejó uno peor que antes**. Repuesta en los dos textos, redactada con el **porqué** y no como prohibición:
el comando es lo que deja constancia.

**Medido por mí:** ese historial **no viaja en la copia ni se restaura** (la restauración sólo toca medios y
carátulas), así que **una restauración no lo rebobina**, igual que la marca de agua.

### 4 quinquies.4 Los códigos de salida de `melora restore` (2026-11-25)

Los escribo aquí porque **un script del owner los va a usar** y el criterio que los ordena no es obvio:
**el 1 sólo existe mientras no haya avance destructivo.**

| código | significa |
|---|---|
| **0** | la base se restauró bien; si hay aviso informativo va por `stdout` |
| **1** | fallo **ANTES** de tocar la base. `pg_restore` es una sola transacción, así que **es repetible** |
| **2** | rechazada **sin tocar nada**: copia inválida, conexiones abiertas, o error al comprobarlas |
| **3** | la base **YA** se restauró y queda algo a mano: ficheros sin restaurar, o aviso de purgado sin dejar en disco. **No se repite la restauración** |

**La corrección que esto incorpora:** antes el discriminador del 3 era «el aviso quedó sin dejar», y eso dejaba
salir con **1** —el código que invita a reintentar— casos en que **la base ya estaba restaurada**. Un envoltorio que
reintentara ante cualquier código distinto de 0 **habría repetido una restauración destructiva**. Ahora el
discriminador es el avance destructivo, que es lo que de verdad decide si reintentar es seguro.

## 4 sexies. Estado al cerrar el 2026-11-23 y por dónde se sigue

**Cuatro piezas en el árbol, sin comitar hasta medirlas yo.** Las cuatro entregaron con su mutación vista en rojo y
revertida: la **marca de intento** (`backup/failure_mark.py`), el **bucle nocturno** (`backup/nightly.py`), el
**barrido de `.partial`** (`backup/partial_sweep.py`) y el **lector de la clave 15 tomada**
(`backup_pass_lock_is_held` en `data/advisory_lock.py`, con prueba de integración).

**La cadencia la decidió el owner: hora fija 03:00 (D-393).** El bucle implementado duerme un **intervalo**, así
que lo que queda es sustituir la espera por «hasta la próxima 03:00» con el reloj inyectado, más las dos
precisiones anotadas en D-393: qué hacer si el servidor estaba apagado a esa hora, y **UTC o hora local** (lo
implemento como hora local, por el propósito de la decisión).

### Lo que el enganche tiene que garantizar, dicho por quien escribió cada pieza

1. **El barrido no adivina cuál es la copia en curso.** O se llama **antes** de crear la copia nueva, o se le pasa
   `exclude=<directorio de la pasada>`. **Si corre después de empezar a copiar y no se le pasa `exclude`, borraría
   la copia en curso.**
2. **La marca se escribe dentro de la clave 15, antes de volcar** (§4 quater.1). Y hay que decidir qué pasa si
   **escribirla falla**: es deliberadamente no tolerante, así que tal cual **impediría la copia**. Mi decisión para
   el enganche: **intentar la copia de todos modos**, registrar el fallo de la marca y **nombrarlo en el resultado
   de la pasada** para que la API lo asome — un fallo de la marca no puede costar la copia, y tampoco puede ser
   silencioso. Es la tercera aparición del mismo patrón: **nombrar el estado en vez de elegir entre dos silencios.**
3. **El bucle necesita el llavero como proveedor, no como valor.** Medido en `app.py:828-834`: el llavero se carga
   **al primer uso y no al construir la app**, porque `create_app` es **síncrona** y Uvicorn la llama **dentro de un
   bucle activo**. Pasarle un `Keyring` ya resuelto forzaría exactamente lo que ese mecanismo evita.
4. **`partial_sweep.py` importa `_is_backup_name`, que es privado de `retention.py`.** Hay que hacerlo público en la
   pieza que toque los dos ficheros, no dejar la importación de un privado entre módulos.

### Defecto que encontré yo al revisar el lector de la clave, y que queda abierto

`backup_pass_lock_is_held` consulta `pg_locks` **sin filtrar por base de datos**, y los cerrojos consultivos de
Postgres son **por base**. En la instancia del owner es **inerte** —sólo existe `melora`—, pero las pruebas corren
en **cinco bases del mismo clúster**, así que **dos agentes en paralelo pueden verse el cerrojo el uno al otro** y
producir un verde o un rojo falso. El arreglo es añadir
`database = (SELECT oid FROM pg_database WHERE datname = current_database())` al `WHERE`, con una prueba que lo
demuestre tomando la clave desde otra base. **No es un fallo de producción, es un fallo de aislamiento de pruebas**,
y por eso no lo arreglé a las once de la noche: necesita su prueba.

De paso, una afirmación del informe que **corrijo**: el agente dijo que puso `objsubid = 2` por mi indicación y que
no lo midió. Sí está medido, sólo que indirectamente y por una prueba más fuerte: su prueba toma la clave de verdad
y la ve desde **otra conexión**, así que **si `objsubid` fuera otro, esa prueba estaría roja**.

### 2026-11-24: dos errores de diseño MÍOS que encontraron los agentes al implementar

**1. `read_backup_health` usaba UN directorio para dos cosas que viven en sitios distintos.** Mi §4 quater decía
que la marca vive en el volumen de instancia (correcto: una restauración no se lo lleva), pero la misma función
llamaba a `latest_good_backup` con ese mismo directorio — y `retention._good_backup_order_key` **compara el
`instance_id` del manifiesto con el NOMBRE del directorio**, así que ése sólo puede ser `<backup_root>/<instance_id>`.
Con un solo parámetro, la función **nunca** habría encontrado una copia buena: `never_run` o `failed` **siempre**,
incluso con copias perfectas, y la pantalla de administración mintiendo.
Arreglado con dos parámetros **sin valor por omisión** (`mark_directory`, `backups_directory`) y el motivo escrito
en el docstring. **La prueba que lo caza es la que pone la marca en un sitio y copias buenas reales en otro** — y es
la prueba que con un solo parámetro **era imposible de expresar**, que es exactamente por lo que el defecto existió.

**2. El barrido de `.partial` se saltaba en silencio.** Mi encargo le dio al enganche un parámetro
`backup_instance_directory` opcional, y cuando faltaba la función devolvía `(None, None)`: ni error ni estado. Un
parámetro cuyo olvido no produce nada es **la misma clase de defecto** que llevo tres días cerrando.
Arreglado **quitando la ocasión en vez de añadiendo un estado**: el directorio se **deriva** de
`backup.directory.parent` y el barrido pasa a correr **después** del volcado con `exclude=backup.directory`, que es
para lo que ese parámetro se diseñó. Coste aceptado y escrito: una pasada cuyo volcado falla no barre, así que los
restos se limpian en la pasada siguiente que funcione — tolerable porque el barrido existe para restos **viejos** y
porque la retención, que libera mucho más espacio, también corre después del volcado.

**Lo que los dos tienen en común, y es la lección:** los dos los encontró **un agente implementando**, no una
puerta revisando ni la batería ejecutando. Un encargo que obliga a escribir una prueba del caso real obliga a
tropezar con el diseño que no cabe.

### Residuo de método anotado hoy

Una mutación puede dar **cuelgue en vez de rojo** y entonces no sirve como evidencia: la del bucle se tragaba
`CancelledError` y el pytest se colgó hasta el límite de 120 s. **Toda prueba de cancelación o de espera va envuelta
en `asyncio.wait_for`**, para que el mutante dé un `FAILED` legible y rápido.

## 5. Deudas que P7 hereda y no resuelve

- La fila de la clave 15 en `advisory-lock-keys.md` **se comita junto al ayudante que la usa**, no antes: un registro
  que anuncia una clave que nadie toma es una mentira pequeña pero es una mentira.
- El marcador de purgado pendiente de Last.fm (de P6) necesita **asomar en la API de administración**; sin eso el
  owner no se entera de que tiene un borrado obligado por los términos del proveedor pendiente.
- La medición del *bind* a un disco externo sigue pendiente y es la que de verdad decide T1 y la ventana nocturna.
