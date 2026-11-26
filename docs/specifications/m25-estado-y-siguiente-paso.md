# M25 · Estado y siguiente paso

> Documento **vivo**: se actualiza al cerrar cada pieza. Sirve para retomar M25 sin releer la conversación.
> Última actualización: **2026-11-26 (segunda tanda del día) — la bandera `--accept-journal-loss` ya da la salida
> que el ADR especifica, los TRES bloqueantes de la segunda pasada de puertas están cerrados, y está medido que un
> diario importado acaba con el servidor ARRANCADO.** Batería unidad+arquitectura **8919 pasadas, 30 saltadas**,
> medida por mí sobre lo comitado. Lo de la mañana (un agujero de seguridad del camino normal, no de P9) sigue
> contado más abajo y está cerrado.
>
> ## LO MÁS IMPORTANTE DE LA JORNADA, por si sólo se lee esto
>
> **Medido contra `melora_ci` (nunca `melora`), en transacciones revertidas: desde el rol de la aplicación
> (`melora_app`) se podía hacer nacer en el ESPEJO la línea que anula un borrado**, que ADR-0044 decisión 9 declara
> imposible. Tres sentencias, todas permitidas: subir el contador +1, insertar la fila, dejarla **pendiente**. Y
> `writer._append_pending` **no filtraba por clase**, así que **el vaciado periódico normal la anexaba al diario
> VIVO**, encadenada y con su hash correcto. **Sin perder el diario, sin P9 y sin que nadie ejecute ninguna orden.**
> La guarda que lo impedía (`stage()`) es de Python; esto es SQL y la ignora.
>
> **Cerrado en `53d55fd9`**, en Python y sin migración: una fila legítima de esa clase **ya está en el fichero**
> (nació allí y el paso 8 la copió), así que cae por debajo de la cola y se **marca**; una que se **anexaría** sólo
> puede ser forjada → fallo cerrado. La prueba de que no hay falso positivo ya estaba escrita en un comentario del
> propio paso 8. Detalle y las tres frases mías que corregí: `m25-p9-plan.md` §0.11.
>
> **Síntoma operativo a conocer:** con una fila forjada pendiente, **cada vaciado falla** y el diario deja de crecer.
> Si eso pasa, se mira el **espejo**, no el fichero.
>
> **Queda pendiente, y lleva migración** (tanda del final de M25): endurecer el disparador de `INSERT`, pero
> **condicionado a lo que el paso 8 necesita, nunca por `kind` a secas** — un rechazo por clase habría tumbado la
> reconciliación, y eso ya lo propuse mal yo una vez.
>
> ## LO QUE SE CERRÓ EN LA SEGUNDA TANDA DEL DÍA
>
> - **`--accept-journal-loss` ya hace lo que el ADR dice** (`fda58195`), y en sus **dos mitades**, porque la primera
>   sola es una trampa: permitir escribir sin resembrar dejaría el arranque negándose igual y **la exportación
>   gastada**, que es de un solo uso. Apartar el punto de control va **antes** de escribir, y revertirlo si el
>   diario no se escribe (`a15769ed`) — sin eso, **un primer intento fallido desactivaba en silencio la comprobación
>   de frescura** para el segundo.
> - **Los tres bloqueantes de la segunda pasada de puertas**, los tres verificados por mí antes de encargar:
>   D-404 estaba en **una** de las tres órdenes y una tubería resucitaba cuentas (`2a99412f`); un **Ctrl-C** en el
>   momento justo dejaba el diario escrito, sin apunte y sin aviso, con salida 130 (`28d548d9`); y **tres** frases
>   negaban una salida que ya existe (`1017daae`) — la tercera la encontré yo y además **recomendaba el remedio
>   equivocado**.
> - **Medido lo que decidía si P9 cumple:** un diario importado dispara la señal **S2** de la compuerta, pero la
>   reconciliación la **abre sola** y no reescribe el diario, así que el operador acaba con el servidor **arrancado**.
>   Prueba de integración `test_journal_ahead_of_mirror_gate.py`, ejecutada también por mí.
>
> ## SIGUIENTE PASO AL RETOMAR, en orden
>
> 1. **La orden de consola de importar**, con lo que falta de ella: enseñar **N antes** de la declaración tecleada
>    (el motor da una entrada de sólo validar para eso: la consola **no** debe calcular N por su cuenta), avisar
>    cuando la resiembra falló, **avisar de que la reconciliación posterior revoca todas las sesiones** de la
>    instancia, y que el caso de «reversión fallida» salga **3** y no 2, porque ahí **sí** se tocó algo.
> 2. **La otra mitad de D-403:** la bandera de `rebuild-from-db` con la declaración **inversa** (la base **sí** se
>    restauró). Trampa ya identificada: hace justo lo que la declaración tecleada actual prohíbe, no pueden convivir
>    en una invocación, y las guardas de señal de restauración tienen que dejarla pasar **a ella y sólo a ella**.
>    **Y hay que mirar antes qué hace `rebuild.py` con un punto de control por delante**, porque es el mismo
>    problema de §0.13 por otra puerta: una reconstrucción desde un espejo restaurado acaba **por debajo** del punto
>    de control que sobrevivió, así que probablemente necesite el mismo apartado y la misma resiembra.
> 3. **El re-cierre de las dos puertas** sobre todo lo escrito después de su segunda pasada.
> 4. **Las decisiones que son del owner, no mías**, las dos para el cierre de M25:
>    - endurecer o no la **compuerta de arranque** (ADR-0044 **decisión 8** la dejó blanda **a propósito**, porque
>      negar el arranque «no tendría salida hasta que exista P9»; **P9 es esa salida**);
>    - la **revisión que el código se prometió a sí mismo** y que no consta: la tolerancia de la importación a un
>      punto de control **ausente o inverificable** (`checkpoint.py`, comentario de `CheckpointReading`; §106 de
>      improvements). Probablemente se quede, pero concluirlo es parte de cerrar P9.
>
> **Lo que NO ha cambiado y sigue siendo deuda con el owner:** su base en **0074** con trece migraciones por entrar
> —**P9 no añade ninguna**, medido—, la imagen de `api` sólo hasta la **0076** (**rehornear api+worker juntos**), y
> el paquete de prueba **uno solo al final** (D-384). Nada de P9 está enganchado a su servidor.
>
> **P8 (la pantalla de Almacenamiento) convergió en CINCO pasadas de puertas:** encontraron defectos de
> comportamiento en las cuatro primeras y **nada en la quinta**, que es el criterio con el que se cerró. Medido al
> cerrar: cliente **5292**, unidad+arquitectura **8714**, integración **3371 pasan, 1 omitida** más las **9** de T1
> (así que la próxima batería completa debe dar **3380 pasan, 1 omitida**). Decisiones del owner en P7/P8: D-397 a
> **D-402**.
>
> **P9 es más de lo que su título dice.** Además de las cuatro órdenes de §8.6/§8.7, ADR-0044 **decisión 8** exige
> **revisión al cerrarla** de la compuerta de arranque: P5 la dejó blanda **a propósito** —un checkpoint ausente o
> inverificable registra error y el arranque **sigue**— porque negarlo «no tendría salida hasta que exista P9». P9
> **es** esa salida, así que al cerrarla hay que decidir si la compuerta se endurece.

## 0. SIGUIENTE PASO, en orden

**Cabeza de alembic: 0087.** Unidad+arquitectura: **8270 pasan, 14 omitidas** (≈98 s). Integración completa, medida
sobre **`b8758f05`** y contra **`melora_ci`**: **3360 pasan, 1 omitida** en **2 h 15 m 24 s**, **cero `FAILED` y
cero `ERROR`**. Cuadra con las 3361 recogidas sobre el mismo árbol. La omitida es condicional y preexistente
(`conftest.py`, `test_backup_snapshot_readers.py`, `test_delete_user_account_function.py` o
`test_search_result_materialization_concurrency.py`), no de P6/P7.

> **La batería va contra `melora_ci` y no contra una alternativa a propósito:** `tests/integration/seed_merged_artist.py:45`
> y `test_reconciliation_wiring.py` llevan ese nombre de base **escrito a mano**, así que en otra dan rojo sin que
> haya regresión. Las cinco bases aíslan **datos**, no nombres literales.

### 2026-11-24: BLOQUEO de §93 CERRADO (`26fded61`), y las tres decisiones de la mañana

**Medido por mí:** **8345 pasan, 16 omitidas** en unidad+arquitectura, cero rojas. Y la evidencia que importa:
**177 pasan en el contenedor de producción** (Python **3.12.16**, uid 999) para los cinco ficheros tocados, **cero
rojas y cero omitidas** — primera vez que se ejecutan completos allí.

- **La garantía se mudó a la frontera.** Estaba impuesta por una lista de clases **dentro** del módulo del
  marcador, cuando es una propiedad del punto de la restauración. Ahora hay guarda en `restore.py`, atrapa
  `Exception` y **nunca** `BaseException`, y **no se convierte en silencio**: el último recurso deja el aviso de «no
  se pudo determinar» con `backup_taken_at=None`, y el estado viaja en el resultado hasta un mensaje del CLI por
  `stderr`, porque el operador está en esa terminal.
- **Las tres causas raíz, cerradas donde nacen:** el `OverflowError` de `astimezone` (una fecha fuera de rango pasa
  a ser ilegible), el lector de la marca de agua acotado con `lstat` + `O_NOFOLLOW` + `fstat` (**una FIFO bloquea en
  el `open`**, así que un tope de tamaño no bastaba), y los predicados de `pathlib` dentro del `try`.
- **Y un hallazgo peor que el aborto porque era silencioso:** un `started_at` lejano **en UTC** no desborda, sale
  «posterior a cualquier purgado» y acababa **borrando** un aviso confirmado válido. `validate_backup` ahora lo
  **rechaza antes de `pg_restore`**, reutilizando la regla de `retention` (el `started_at` es el instante del
  nombre, con la tolerancia de 2 s que ya existía).
- **Una prueba «sólo POSIX» que no se había ejecutado nunca en ninguna parte** fallaba en Linux con `ENOENT`.
  Comprobado en un árbol auxiliar que fallaba igual en `536f4bbd`: **no era regresión**. `make_directories` exige
  que su base exista y en producción los dos base son **puntos de montaje de volumen**; queda el contrato escrito y
  la prueba reflejando producción, y con eso sus aserciones de modos `0700`/`0600` corren por primera vez.

**Decisiones del owner (2026-11-24), todas registradas:**

1. **Alinear el entorno local a Python 3.12** (mejoras **§94**). Medido: en su máquina sólo hay **3.14** y no hay
   `uv`, así que **hace falta instalar 3.12** — es un paso suyo. `winget` está disponible (v1.29).
2. **La nocturna se hace al arrancar si ese día no se hizo** (D-393).
3. **Las 03:00 son hora local del servidor**, no UTC (D-393).

1. **Lo que queda de P7**, con los estados y las guardas ya decididos en **§4 quater** de `m25-p7-plan.md`: la
   **marca de fallo** (fichero del volumen `instance`, escrita **dentro de la clave 15**), el **programador
   nocturno** en `api` junto a `run_periodic_flush`, el **barrido de `.partial`** (pieza que los docstrings
   anuncian y que **no existe** en `src`), y la **API de administración**. Dos guardas que las mediciones de hoy
   obligan: la pasada se niega si hay `restore-pending` —medido: `api` comprueba la compuerta **sólo al arrancar** y
   `melora restore` **no toma la clave 15**—, y `in_progress` se lee de `pg_locks`, no de memoria.
2. **Nada de P7 está enganchado a ningún bucle todavía**, así que el servidor del owner **no cambia de
   comportamiento** con lo comitado hasta `b8758f05`.
3. **La batería completa, una sola vez al final**, después de los **dos** enganches de `app.py`, no una por
   enganche.

### Cerrado el 2026-11-23: el arreglo del BLOQUEO de P6

1. El marcador de «purgado de Last.fm pendiente» se
   escribía al reaplicar una línea `external_account_unlinked` y de ahí concluía «hubo un purgado». **Esa línea la
   escriben dos sitios con payload idéntico** —el purgado de instancia y la **desvinculación normal de un
   usuario**—, así que el detector falla en los dos sentidos: falso positivo que hace que el operador borre los
   datos de Last.fm de **toda la instancia**, y falso negativo (purgado sin vínculos vivos) que deshace en silencio
   un borrado obligado por los ToS. Detalle y las seis precisiones del remedio en **mejoras §87**.

   **El remedio, en tres encargos partidos por fichero:** A1 `purge_pending_marker.py` (marca de agua + quitar el
   `--yes` del texto + los defectos del propio fichero) · A2 `restore.py` y `reconciliation_run.py` (la comparación
   contra `started_at`, poner **y quitar** el marcador, y retirar de la reconciliación **sólo** la escritura del
   marcador, **no** el recuento: la guarda de diccionario exacto de `test_restore_close.py` necesita esa clave) ·
   A3 `instance_purge.py` y `cli.py` (escribir la marca de agua, **negarse** mientras exista `restore-pending`, y
   comprobar y reportar el retorno del vaciado del diario).
2. **Re-puerta del arreglo** y **después** la batería completa. **Puertas primero, batería al final**: lanzarla en
   paralelo costó cuatro baterías de 2 h 20 tiradas el 2026-11-22, y hoy la quinta habría caído igual.
3. **P7**, con el plan ya escrito en **`docs/specifications/m25-p7-plan.md`**: no lleva migración (la marca de
   fallo vive en el volumen `instance`), la **clave 15** de cerrojos está escrita en el registro **sin comitar a
   propósito** —va con el ayudante que la toma—, y el reparto en tres lotes está en su §4.
4. **Antes de recontar cualquier batería:** `pytest tests/integration --collect-only -q` sobre **el árbol que se va
   a medir**.

**Deudas con el owner, en vigor:** la base del owner sigue en **0074**, así que entrarían **trece** migraciones de
golpe y le debo medición antes/después estilo D-379; la imagen de `api` sólo lleva hasta la **0076**, así que hay
que **rehornear `api` y `worker` juntos** antes de cualquier prueba suya que dependa del servidor; y el paquete de
prueba es **uno solo al final** (D-384).
>
> **Aviso de método, aprendido hoy:** este documento estuvo **día y medio desfasado** (decía que P2b no había
> empezado cuando ya estaban hechas P2b, P2c, P2d, P3 y P4: **92 commits** por medio). Un documento de relevo que
> no se actualiza es peor que no tenerlo, porque se lee con confianza. Las secciones 2, 3 bis y 7 de abajo
> describen la jornada del 2026-11-20 y **no** se han reescrito: valen como historia, no como estado.

## 1. Dónde estamos

**M25 (copias de seguridad, restauración y recuperación)** tiene el descubrimiento, las decisiones de alcance y el
ADR **cerrados**. De las nueve piezas, **cinco y media están entregadas**:

| pieza | estado |
|---|---|
| **P1** · migración 0075, endurecimiento del diario | **entregada y enmendada.** Revisada, auditada, y las dos revisiones cerradas |
| **P2a** · fontanería (imagen, volumen, rol, ajustes) | **entregada.** Revisada y auditada; **los seis hallazgos, cerrados** |
| **P2b** · volcado y manifiesto | **entregada y cerrada** (2026-11-20). Dos puertas completas, los cuatro informes PASS |
| **P2c** · copia de ficheros · **P2d** · exportación del diario | **entregadas** |
| **P3** · validar y ejecutar una restauración, `melora restore` | **entregada** |
| **P4** · compuerta de restauración y reconciliación | **entregada, en ronda cuatro.** Tres pasadas de las dos puertas dieron **BLOCK** y todos los hallazgos graves eran de diseño del orquestador; la cuarta dio **APROBADO** en las dos, con un hallazgo medio en el que **convergieron solas** y que se está cerrando (ver mejoras §80) |
| **P5** · validación del checkpoint al arrancar | **CERRADA** (2026-11-22). **Seis** lecturas de las dos puertas, **tres con BLOQUEO** —los tres el mismo defecto de diseño del orquestador— y las dos últimas en **APROBADO**. Batería completa pendiente, la cubre P6 |
| **P6** · aviso de purgado de Last.fm pendiente | **CERRADA** (migración 0087). Su re-puerta dio BLOQUEO por una señal que no podía responder la pregunta; remedio en la marca de agua del volumen de instancia. **Pendiente de raíz, y lleva migración:** el recibo del purgado en la base (mejoras, y `m25-p7-plan.md`) |
| **P7** · nocturna, marca de intento, retención, API de administración | **CERRADA** (2026-11-25). Once rondas de puertas el 24 y cuatro más el 25. D-397 (intervalo mínimo de 1 h desde el último **intento**) y las catorce respuestas del `POST`, tabuladas en `m25-p7-plan.md` §4quinquies.3 |
| **P8** · la pantalla de Almacenamiento | **CERRADA** (2026-11-25), cinco pasadas de puertas. Ficha: `m25-p8-plan.md`. D-400 (fila nocturna de **solo lectura**), D-401 (los dos avisos aquí), D-402 (la pantalla lee el resultado de una pasada que acaba **saltada después del 202**) |
| **P9** · caminos de pérdida y restauración histórica | **en curso: 2 órdenes completas y el motor de importar cerrado** (2026-11-26). Batería unitaria **8832 passed, 30 skipped**, medida por mí. Lo escrito hoy **no ha vuelto a pasar las puertas**: el re-cierre es `273386a3..HEAD`. Antes: **1 de 4 órdenes completa.** `melora restore-historical --ignore-tombstones` entregada con unitarias, **prueba de aceptación** contra base y disco reales, y **las dos puertas pasadas con sus hallazgos cerrados**. Ficha: `m25-p9-plan.md`, con §0.3/§0.4 (el diseño que se tiró y el que lo sustituye, medidos), §0.5 (lo que quedó encolado y **se cerró**) y §0.6 (el límite que queda abierto a propósito). **P9 no lleva migración**, medido. Faltan las tres órdenes restantes, los mensajes de salida de S4/S5 y el re-cierre |

### P5, lo que quedó hecho y lo que quedó decidido que NO se hace

Cinco cosas, y la mitad salieron de que la auditoría atacara el diseño en vez de revisarlo:

1. **La comprobación simétrica contra el espejo.** Si el mayor `generation` ya anexado según el espejo supera la
   cola del fichero, al diario le faltan líneas que se dieron por escritas ⇒ no se arranca. **Nadie** comprobaba
   esa dirección. Con la demostración **en el código** de que no puede tapar la compuerta de restauración:
   la compuerta salta con `contador < última_del_fichero` y esto con `max_anexado > última_del_fichero`, y las dos
   juntas serían `contador < última < max_anexado ≤ contador`, imposible porque `stage()` confirma la fila y el
   contador en la misma transacción.
2. **El cableado del checkpoint en la fase 1**, con cuatro negativas distintas y diagnosticables. Parámetros
   **obligatorios**, sin valor por omisión: un llavero opcional que se saltara la validación al olvidarlo sería un
   fallo abierto silencioso.
3. **El blanqueo, que era el hallazgo ALTA y el más valioso del milestone.** `write_checkpoint` sólo se negaba si
   el checkpoint iba *por delante*, así que el vaciado periódico **re-firmaba una cola falsificada en menos de
   60 s**: P5 estaba construyendo un detector que se desactivaba solo.
4. **El checkpoint inverificable se aparta en vez de pisarse**, porque un subsistema que existe para conservar
   pruebas no puede borrar la suya en un minuto.
5. **Decidido que NO se implementa** (ADR-0044 decisión 8): detectar la cola añadida **por encima** de la
   generación firmada. El discriminador tiene un falso positivo **sin salida** —base restaurada con el checkpoint
   legítimamente atrasado— que saltaría en la fase 1 **tapando la compuerta**. Revisión obligada al cerrar P9.

**Y una trampa de plataforma que conviene no volver a pisar:** el arreglo del punto 3 necesita el sha de una línea
**dentro** del callback del vaciado, que corre con el cerrojo exclusivo puesto. Reutilizar `read_journal_fields`
abre un **segundo descriptor** y pide otro cerrojo. Medido: **choca en las dos plataformas** (`BlockingIOError` en
Linux, `PermissionError` en Windows). Lo que sí se salta el cerrojo en Windows es **`_read_journal_bytes` de
`reconcile.py`**, a propósito y con su rama documentada, y por eso reutilizarlo ahí habría salido verde aquí y se
habría colgado en el contenedor. (La primera versión de esta nota decía «en Windows no hay bloqueo»; **era falsa**,
medida sólo en Linux.)

### P5: la causa raíz de sus tres bloqueos, que es lo que hay que recordar

Este subsistema tiene **tres puntos donde se produce una firma** —el avance del checkpoint en el vaciado, la
exportación de la copia y la validación del arranque— y **toda comprobación tiene que existir en los tres**. Los
tres bloqueos fueron el mismo defecto: una comprobación que vivía **sólo en el arranque**. Y no basta con extraer
la comprobación a una función compartida —se hizo en la segunda ronda y volvió a divergir—: lo que divergía era la
**lista** de comprobaciones, no la función. Al cerrar, las dos puertas construyeron **por separado** la tabla de
las cinco comprobaciones cruzada con los tres puntos, y coinciden. Ver mejoras §83 y §84.

### P5: lo que quedó abierto, todo BAJA y con decisión escrita

1. **El tope de ventana no se aplica en el arranque.** Es un callejón **determinista** —mismo diario, vence en cada
   arranque— con un mensaje que manda a reintentar algo que no va a cambiar. **Se arregla con P6** (paso 1 de §0):
   aplicar el tope y **arrancar**, no negarse. Umbral muy por encima de 50 000 líneas; la instancia del owner tiene
   **45**, así que no le alcanza.
2. **Dos comentarios que prometen de más** (van **quince** en el milestone): el contraste de `(0, cola]` sustituye
   la comprobación anterior **sólo en parte** —las líneas sin fila las cubre la compuerta de restauración—, y el
   límite de cliente acota la espera **a la base** bajo el cerrojo, no la lectura del fichero ni la firma.
3. **Una consulta vacía inocua** en la lectura del techo del espejo, con rango `(0, 0]`.
4. **Retención del cerrojo durante la limpieza de la conexión** tras vencer el límite: el `__aexit__` del motor
   contra un servidor colgado no lo cubre ningún límite. **Hipótesis sin medir**, anterior a P5; se mediría
   deteniendo PostgreSQL con `SIGSTOP` bajo un vaciado.
5. **Abiertas por decisión** (ADR-0044 decisión 8, revisables al cerrar **P9**): la mitad de «línea nueva sin fila»
   y la carrera estrecha de una fila pendiente con generación ≤ la cola.

**Nota de despliegue, ya contestada:** una instancia con diario y **sin** checkpoint contrastaría el diario entero
en su primer arranque con este código. **Medido:** la del owner tiene checkpoint en la generación **45** y coincide
con el fichero, así que no le aplica.

### P6, medida por adelantado (2026-11-22) para no gastar turnos de agente en re-descubrirla

Son **dos piezas distintas** que comparten milestone, y las dos necesitan **migración**, así que cada una obliga a
la batería completa (`.claude/rules/server.md`).

**a) `credential_state` / `CREDENTIAL_RESET_REQUIRED`.**

- **Medido: la columna `app_user.credential_state` NO existe.** El docstring de la 0007 **no** se equivoca al
  nombrarla: dice que queda fuera de alcance **a propósito** por D-104, porque en M5b no tenía escritor y «una
  tabla sin escritor es un esquema que nadie ha probado contra un uso real». Hay que crearla.
- **Para qué, según D-105:** hoy `melora break-glass` sólo **avisa** de que la contraseña que pone debe cambiarse
  en cuanto el Owner entre; no lo obliga. Obligarlo es esto, y el propio docstring del comando lo dice como
  consejo, no como garantía.
- **El segundo escritor es la reconciliación**, y el motivo es sólido: una base restaurada tiene hashes
  **antiguos**, así que una contraseña vieja volvería a funcionar. El diario registra `credential_changed` pero
  **no** el hash (D-88 prohíbe hashes en el diario), así que la reconciliación sabe *que* alguien la cambió
  después de la copia y no *a qué*. Lo único seguro es marcar a esos usuarios para restablecimiento forzoso.
- **Medido que no es un callejón sin salida** —la pregunta que había que hacerse antes de forzar nada—: existe un
  flujo completo de restablecimiento desde la migración **0063** (tabla `credential_reset`, con emisión, canje y
  revocación auditados, y `credential_reset_redeem` en el canje). Así que forzar el restablecimiento tiene salida.
  No hace falta preguntar nada al owner.
- ADR-0039 §306 sitúa en M25 añadirlo **al canje**.

**b) El tipo `external_account_unlinked`.**

- **Medido:** el `CHECK` `ck_security_journal_entry_kind` tiene hoy **nueve** tipos, y `JOURNAL_KINDS` en
  `format.py` los repite (lo vigila una prueba de arquitectura). La 0056 lo excluyó **a propósito** —«lo añade M25
  con su lector, en una migración propia que ampliará el CHECK»—.
- **Hay una prueba que hoy afirma que NO existe:** `tests/architecture/test_security_journal_migration.py:33`
  (`assert "external_account_unlinked" not in kinds`). Esa línea **tiene que invertirse** en la misma pieza, y es
  la señal de que la pieza está completa.
- Reaplicarlo es *fail safe* (ADR-0012): se vuelve a eliminar la credencial restaurada y el usuario vuelve a
  enlazar. Hoy el tipo está en `_NOT_THIS_PIECE_KINDS` de `reapply_plan.py`.

**Migraciones en juego:** la cabeza es la **0086** (`0086_claim_jobs_restore_gate`). La base del owner sigue en
**0074**, así que entrarían **doce de golpe** (0075–0086) y le debo una medición antes/después estilo D-379 antes de
moverla. La imagen de `api` sólo lleva hasta la 0076: **hay que rehornear `api` y `worker` juntos** antes de
cualquier prueba del owner que dependa de un cambio de servidor.

**Tres trampas de migración** que una pieza nueva tiene que respetar: `test_backup_snapshot_readers.py` (su
`_PROBE_REVISION` debe ser el `down_revision` de la cabeza aplicada, hoy `0085_restore_state_notify`; la
autorreparación reaplica la cabeza, así que su `upgrade()` tiene que ser idempotente),
`test_backup_table_classification.py` y `test_owner_bootstrap.py` (una tabla nueva que referencie `app_user` va
añadida a su `TRUNCATE`).

**Medido en la instancia viva del owner el 2026-11-22**, para P5 y porque P5 convierte en negativa de arranque algo
que hoy es un aviso: checkpoint en la generación **45** con sha `7e5908…962d`, cola del fichero del diario en la
**45** con **el mismo** sha y 45 líneas, y en la base el contador a **45**, máximo anexado **45** y **cero**
pendientes. Las dos mitades de P5 pasan en su instancia: **no le negarían el arranque**.

**Decisiones del owner vigentes:** D-381 (M25 es el milestone) · D-382 (las copias las gestiona Melora) ·
D-383 (el llavero nunca viaja con las copias) · D-384 (**un solo paquete de prueba al final**; sobre el paquete, no
sobre los encargos) · D-385 (una restauración invalida también las invitaciones) · D-386 (ADR-0044 aprobado) ·
**D-387 (el rol `melora_backup` se crea ya en el clúster del owner)**.

## 2. Lo que estaba en marcha: cerrado en verde

**La batería de integración completa de la migración 0076** terminó el **2026-11-20**:
**3152 pasan, 1 saltada, salida 0**, en **2 h 11 min 49 s**. Cero `FAILED`, cero `ERROR`.

**3152 = 3142 + las 10 pruebas nuevas de `test_backup_role_grants.py`** (contadas con `--collect-only`), o sea
**cero regresiones y ninguna prueba perdida**. El recuento es la comprobación que importa: un número distinto
habría sido un hallazgo aunque la batería saliera verde, en cualquiera de las dos direcciones.

**Dos avisos sobre el alcance de esa medición**, para que nadie la dé por más amplia de lo que es:

- Se lanzó **antes** de `d8405cba` (endurecimiento del script de inicialización) y de `1d4fc3c0` (prueba de
  arquitectura de la 0076). Ninguno de los dos está en `tests/integration`: el script no lo ejecuta ningún test, y
  la prueba de arquitectura va en la batería corta, que cerró en **7739 verdes, 3 saltadas**.
- `melora_ci` **ya estaba en `head`**, así que la batería mide el **estado del clúster**, no el fichero de
  migración. Por eso hacía falta además la prueba de arquitectura: una 0076 vaciada pasaría la de integración.

**La batería anterior, la de la 0075 enmendada**, cerró el 2026-11-19 a las 23:22 con **3142 verdes, 1 saltada,
salida 0** en 2 h 12 min 43 s, con recuento idéntico al de antes de la enmienda. Queda anotada en el bloque P1 de
`m25-backup.md` y en la medición 5 de ADR-0044.

**No queda nada corriendo.** El siguiente que retome esto empieza por el **paso 7** de abajo, con el árbol limpio.

## 2 bis. EL SIGUIENTE PASO DE VERDAD (2026-11-21) — manda sobre la sección 3

La sección 3 describe el orden del 2026-11-20 y está **cumplida entera**. Lo que queda hoy:

**A. Cerrar los hallazgos de las dos puertas de la ronda dos de P4.** Las dos dieron **APROBADO CON RESERVAS**
sobre `8d95edf3..HEAD`. Cerrados ya: **H2** (la 0082 revocaba al rol literal mientras la 0079 concedía al
configurado — *fail-open* para un `REVOKE`; cerrado con la migración **y una prueba del estado final en la
cabeza**), **H1/MEDIA-1** (el 4b fallaba abierto si al llavero le faltaba la versión de clave de una línea),
**H6** (mi comentario circular del `lifespan`), **H7** (la frase de decisión sobre el diario como canal que
concede rol) y **BAJA-6** (vocabulario obsoleto; era duplicado del punto 7 del catálogo de ADR-0044).

Pendientes, por orden: la **atomicidad del traspaso de propiedad** (media transferencia deja cero Owner y la
instancia no arranca nunca; es la imagen espejo de `LAST_OWNER`) · **MEDIA-2** (rechazar `role_changed → owner`) ·
la **0078 y la 0080 al rol configurado** y la prueba de H2 recorriendo **las tres** firmas, no una ·
**MEDIA-3** (congelar la plantilla heredada con un `sha256`) · **L1/F4** (el *lease*: medido, `_HEARTBEAT_SQL` y
`_ASSERT_HELD_SQL` **no** comprueban `lease_expires_at > now()`, así que el docstring «un caducado no revive su
reclamación» es **falso**) · **L2** · **H4** (`credential_reset` en la contención) · **H8** (`claim_reconciliation`
fuera del envoltorio que sanea) · **BAJA-1 a BAJA-4**.

**B. Lo que falta de P4 y no es un hallazgo:** la defensa `LISTEN` de ADR-0010 §3.3.1 y la defensa en profundidad
del worker de §3.3.2 punto 4 (reclamación y exclusión del planificador exigiendo `state = 'idle'`).

**C. Volver a pasar las dos puertas sobre el árbol final** —regla del repositorio: lo escrito después de un gate
se vuelve a revisar— y **una batería de integración completa**.

> **Estado el 2026-11-22.** La cuarta pasada de las dos puertas, sobre `b22744d0..HEAD`, dio **APROBADO** en las
> dos, con un hallazgo medio en el que **convergieron solas** (mejoras §80) que se está cerrando. Hay que volver a
> pasarlas sobre lo escrito al cerrarlo.
>
> **Dos lecciones de método sobre la batería, las dos pagadas con horas:**
>
> 1. **Recontar las pruebas recogidas sobre el árbol que se va a medir, no sobre el anterior.** El árbol final da
>    **3338** recogidas; el de antes de los tres últimos commits daba 3331. Un recuento del árbol viejo no sirve
>    para validar el resultado del nuevo, que es justo para lo que se recuenta.
> 2. **Una batería lanzada antes de un cambio mide un árbol que dejará de existir.** Ha pasado **tres veces** en
>    M25, dos de ellas gastando las 2 h 13 completas. En cuanto se decide tocar código, se mata: la que corría el
>    2026-11-22 se mató a los pocos minutos de decidir el arreglo de §80, y eso ahorró dos horas.
>
> **Y el aviso que no se puede olvidar:** una tarea de fondo ha informado **salida 0 teniendo 3 rojas**. El
> resultado se lee en la **línea de resumen de pytest**, nunca en el código de salida. La última completa, sobre el
> árbol de antes de §80, cerró en **3330 pasan, 1 saltada** en 2 h 13 min 40 s, con recuento cuadrado contra las
> 3331 recogidas.

**D. Sólo entonces, P5–P9:** validación del checkpoint al arrancar, incluida la comprobación **simétrica** de que
el espejo va por delante del fichero (P5) · los dos restos de estado de seguridad, `credential_state` /
`CREDENTIAL_RESET_REQUIRED` y `external_account_unlinked` (P6) · copia nocturna, retención y API de administración
(P7) · la pantalla de Almacenamiento en el cliente Flutter (P8) · caminos de pérdida y restauración histórica (P9).

## 3. El siguiente paso, en orden estricto · HISTÓRICO (2026-11-20), cumplido entero

> **El orden cambió el 2026-11-20, y el motivo importa.** La versión anterior ponía la migración primero y la
> creación del rol en el paso 4. Es imposible: `GRANT ... TO melora_backup` **falla con «role does not exist»**, y
> como el arranque migra, fallarían a la vez el servidor del owner y los 3142 tests, que usan ese mismo clúster.
> Además, una migración tolerante («concede si el rol existe») haría la batería de 2 h **vacua**: 3142 verdes con
> la rama del `GRANT` sin ejecutar ni una vez. **El rol va antes.**

0. ~~Quitar `GRANT pg_read_all_data` del script de inicialización~~ · **HECHO** (`547fa868`). Era urgente y no se
   veía: el paso siguiente es ejecutar ese script en el clúster del owner, así que tal como estaba habría
   **instalado** el camino al superusuario que el ADR acababa de descartar.
1. ~~Hornear la imagen de `api` y comprobar dentro~~ · **HECHO** (2026-11-20). `pg_dump` **17.12**,
   `uid=999(melora) gid=999(melora)`, `/backups` → `melora:melora 700`. Se comprobó con
   `docker compose run --rm --no-deps --entrypoint bash api`, que **no recrea el contenedor en marcha** y por tanto
   **no migra** — importante, porque `restart: unless-stopped` + arranque que migra es la combinación que metería
   la 0075 en la base del owner sin querer.
2. ~~Crear el rol~~ · **HECHO** (2026-11-20, lo ejecutó el owner). Se hizo con `docker compose exec -e …`, **sin
   recrear `postgres`**, porque recrearlo reiniciaría `api` y le haría migrar. **Medido después:** el rol existe,
   `login=true`, `super=false`, `createrole=false`, `bypassrls=false`, **no es miembro de `pg_read_all_data`**,
   tiene `CONNECT` sobre `melora`, y **ningún `SELECT` todavía** — que es el estado correcto, porque eso lo
   concede el paso 3.
   Dos cosas que salieron de aquí: el script **imprimía la contraseña en claro** (arreglado en `ef858665`), y la
   de desarrollo **no se rota** por decisión del owner (D-388). **No vale crear el rol con una contraseña
   temporal**: `create_role` usa `WHERE NOT EXISTS` y **no rota contraseñas** (medición 13).
3. ~~La migración de los `GRANT`~~ · **HECHA y comitada** (`26ca206d`, migración **0076**, escrita por
   `server-engineer`). Estricta, sin rama de tolerancia, con los dos `ALTER DEFAULT PRIVILEGES` y un `downgrade`
   que también los revoca. Verificado por mí además del agente: `melora_ci` en 0076, **0 de 78 tablas y 0 de 3
   secuencias sin `SELECT`**, ninguna escritura, y los privilegios por omisión **probados sobre una tabla creada
   nueva** en una transacción deshecha (mediciones 14 y 15).
4. ~~Probar un `pg_dump` de verdad como `melora_backup`~~ · **HECHO**: salida 0, 475 983 bytes, cero avisos. Era
   obligatorio antes de gastar la batería, porque `has_table_privilege` no demuestra que la lista **baste**.
5. ~~La prueba de integración de la 0076~~ · **HECHA** (`426e390b`, 10 pruebas, `test_backup_role_grants.py`).
   Todo por consulta al catálogo, **sin ninguna lista escrita a mano**, con guarda de no-vacuidad (`total > 0`).
   El agente informó honradamente de que **sólo vio una de sus aserciones en rojo**; las otras tres las muté yo y
   comprobé que discriminan.
6. ~~La batería de integración completa~~ · **HECHA y verde**: **3152 / 1 saltada / salida 0**, 2 h 11 min 49 s.
   Detalle y alcance en §2. Más la de arquitectura (`1d4fc3c0`), que es lo que la de integración no puede ver.
   ~~Pendiente de endurecer la prueba de integración~~ · **HECHO** el 2026-11-20, en **dos** encargos (§67 cierra
   los puntos 1, 2, 3, 4, 8, 9, 13 y 14; **queda abierto sólo el 5**). El fichero pasa de 10 pruebas a **8**: las
   6 parametrizadas de escritura se convierten en **una** consulta al catálogo que ve también las concesiones
   **por columna** y tiene rama propia para secuencias, y se añaden tres aserciones sobre el rol. **Recuento para
   la próxima batería completa: `tests/integration` pasa de 3153 recogidas a 3151, así que debe dar 3150 pasan,
   1 saltada.** No se gastó la batería ahora porque la regla la exige para una pieza **con migración** y ésta no
   añade ninguna: el único cambio en la 0076 es su docstring.
7. **Avisar al owner antes de que su base se mueva**, con medición antes/después estilo D-379. Su base está en
   **0074** y ahora le esperan **dos** migraciones, la 0075 y la 0076; las dos entran **a la vez, al recrear el
   contenedor `api`**, porque `api_entrypoint.py:220` migra al arrancar.

   > **Corrección del 2026-11-20, y conviene no repetirla.** Este paso decía que «la imagen ya está horneada con
   > las dos». **Es falso y lo escribí yo**: la imagen se horneó en el paso 1, *antes* de que la 0076 existiera.
   > **Medido mirando dentro de la imagen**, no deducido: 75 migraciones, la última es la 0075. La 0075 de dentro
   > **sí** es la enmendada (`BEFORE UPDATE ON`, cero `BEFORE UPDATE OF`, igual que el árbol), así que lo único
   > que falta es la 0076.
   >
   > O sea que **antes de avisarle hay que volver a hornear la imagen**, y al avisarle hay que decirle qué entra
   > de verdad. La lección general: **un «ya está hecho» sobre un artefacto construido caduca en cuanto se escribe
   > código nuevo**. Lo que vale es listar las migraciones dentro de la imagen
   > (`docker compose run --rm --no-deps --entrypoint sh api -c "…"`, que **no recrea el contenedor en marcha**).
8. **P2b**, el volcado y el manifiesto. El **manifiesto ya está fijado entero** en `m25-backup.md` §1 (trozo P2),
   para que P2b, P2c y P2d no inventen tres formatos.

## 3 bis. Commits que NADIE ha revisado todavía

`.claude/rules/milestone-gates.md` exige que **todo código escrito después de la revisión vuelva a pasar por
revisión y auditoría antes del APROBADO**, y el alcance del re-cierre es el diff nuevo. La revisión y la auditoría
de la 0076 se cerraron **antes** de estos commits, así que éstos entran en el re-cierre acumulado:

| commit | qué | por qué importa que se revise |
|---|---|---|
| `d8405cba` | endurecimiento de `01-init-roles.sh` (`\getenv`, sin `;`, señal «creado»/«ya existía») | **es manejo de credenciales y no lo ha revisado nadie de forma independiente** |
| `1d4fc3c0` | prueba de arquitectura de la 0076 | es la única que vigila el fichero de migración |
| `c6e140a8` | endurecimiento de la prueba de integración + docstring de la 0076 | cambia lo que la batería demuestra |
| (el de retirar `MELORA_DB_BACKUP_USER`) | `config.py`, compose, script y README | toca la forma pública de `Settings` |

~~**Lo que todavía falta y es lo más delgado del conjunto:** el script `01-init-roles.sh` no lo ejecuta ninguna
prueba~~ · **HECHO el 2026-11-20** (ADR-0044 medición 23). El script **sigue sin tener prueba automática** —eso no
cambia—, pero se ha ejecutado **entero** sobre un clúster **desechable**, fuera del compose y borrado después:
primer arranque con las cuatro líneas «creado», **cero contraseñas en `docker logs`**, cuatro verificadores
`SCRAM-SHA-256$`, base creada, `CONNECT` y los dos `timeout` del worker; y reejecución **con contraseñas
distintas** dando las cuatro líneas «ya existía (contraseña sin cambios)» y **cero** apariciones de las claves
nuevas. Importaba porque lo verificado por la mañana era una **réplica** del bloque `psql`, con la indentación
cambiada respecto al fichero real.

**Fragilidad que salió de ahí, no urgente:** la reejecución depende de que **`POSTGRES_USER` esté en el entorno del
contenedor**, y la imagen no lo garantiza — su *entrypoint* lo asume sólo dentro de su propio proceso. Con el
compose sí está (lo fija desde `MELORA_DB_SUPERUSER_USER`), así que el camino documentado funciona; pero un
`docker run` pelado falla con `POSTGRES_USER: unbound variable`.

### 3 ter. El gate: revisión y auditoría HECHAS el 2026-11-20, las dos PASS

Las dos corrieron en paralelo (son read-only) sobre el diff acumulado `426e390b..HEAD`, **sin `docs/`**.
**Veredicto de las dos: PASS, nada bloqueante.** Lo que importa no es el PASS sino en qué coincidieron:

**Las dos encontraron el mismo agujero por caminos distintos** (revisión M1, auditoría B9): la prueba se llama
«no puede escribir nada» y recorría sólo `pg_class`, cuando el camino de escritura canónico de este proyecto para
un rol sin `INSERT`/`DELETE` es una función `SECURITY DEFINER` de `melora_owner`, y PostgreSQL concede `EXECUTE` a
`PUBLIC` al crear una función. **Hoy no hay defecto en producción** —las migraciones hacen su `REVOKE ALL … FROM
PUBLIC`—; lo que faltaba es que **nadie vigilaba ese invariante**.

Lo medí yo antes de encargar el arreglo, y **corrige a los dos** (medición 26): la consulta del revisor estaría
**roja hoy** (38 de 67 funciones), y la del auditor (`prosecdef`) da **0 de 23**, que es la correcta.

**Dos hallazgos míos sobre sus hallazgos, los dos medidos:**
- La auditoría dijo que el `melora_owner` literal de la 0076 «no falla, simplemente no hace nada». **Falla
  ruidosamente** (medición 25). Eso baja la gravedad de alto a medio y, con la segunda mitad de esa medición
  —`melora_app` también está literal en 0067/0068/0069—, **decide que la 0076 no se toca**.
- La revisión señaló con razón que **la batería completa no se ha ejecutado sobre el árbol que se entrega**: el
  3152 viene de un árbol anterior a `c6e140a8`, que cambió la recolección. Es exactamente lo que yo mismo escribí
  en ese commit. Queda como deuda **antes del paquete de prueba**, con el recuento tomado fresco de
  `--collect-only`, porque el 3150 que predije caduca en cuanto se añadan pruebas.

**Lo que se arregla ahora** (encargado el 2026-11-20): la barrida de `EXECUTE` sobre `SECURITY DEFINER`, el
**control positivo** contra `melora_app` —que demuestra que los predicados saben decir «sí» **sin mutar ningún
rol**, que era la limitación de la batería anterior—, la ausencia de pertenencias en `pg_auth_members`, y tres
arreglos pequeños del fichero de prueba.

**Lo que se aplaza con decisión explícita:** parametrizar el nombre del owner en la 0076 (es coherente con el resto
del proyecto; la incoherencia real es que `README.md` presenta tres variables como configurables cuando el SQL las
fija, y es anterior a M25), y el endurecimiento del script de init que pidió la auditoría (`set +x`, `-X`,
`log_min_error_statement`, validar que los nombres no colisionen) — que va en su propio encargo porque
**la medición 23 caduca en cuanto el script cambia** y hay que reejecutar el clúster desechable.

**Y los commits de estos arreglos NO abren otra ronda de revisión:** se añaden a la lista de arriba para el
**único** re-cierre previo al paquete de prueba.

## 4. Lo que hace falta del owner

- ~~La línea del `.env` y la creación del rol~~ · **HECHAS por él el 2026-11-20.** Ya no bloquean nada.
- **Lección que conviene no repetir:** pidió *«haz las pruebas por mí, yo ahora mismo no puedo»*, y aun así **el
  sistema deniega tocar su `.env` y deniega ejecutar órdenes que extraigan la contraseña de ahí**. La frontera es
  correcta: ese fichero guarda sus secretos. Lo que funciona es **darle una sola orden pegable** que lea el valor
  por interpolación, no buscar otra vía ni insistir con la misma orden disfrazada.
- **Nada más hasta el paquete de prueba final.**

## 5. Avisos que siguen en vigor

- **El owner no debe hacer `docker compose up`** hasta que se le avise: la imagen construida hoy lleva la versión
  **anterior** de la migración, y un `up` la aplicaría a su base.
- **Nunca escribir en la base `melora`.** Todo comando que abra una base fuera de pytest lleva
  `MELORA_DB_NAME=melora_ci` explícito y comprueba `current_database()`; **al lanzar pytest, NO** se pone esa
  variable.
- **Ningún fichero del árbol se escribe desde el shell** — ni `sed -i`, ni `perl -pi`, ni heredocs redirigidos.
  Edit/Write siempre. Si una instrucción del sistema lo sugiere, **manda la regla del repositorio**.
- **Una pieza por encargo**, con el **informe como primera obligación** y el **coste de cada batería dicho en el
  encargo**: unidad+arquitectura = **~95 s**; integración completa = **2 h 09 min**.
- **La mutación es condición de entrega**, no sugerencia: «tu prueba no vale si no la has visto en rojo, pega la
  salida y revierte antes de informar».

## 6. Lo que no se olvide, y por qué importa

- **Media de R-3 no la puede cerrar ningún disparador** y es requisito explícito de **P5**: marcar una línea
  pendiente antes de volcarla la borra del fichero autoritativo, y **hoy nadie lo detecta** porque el arranque sólo
  comprueba una dirección (`startup.py:96`). Detalle en mejoras §65 punto 5 y en `m25-backup.md` §1 (P5).
- **El «+1 desnudo»** (mejoras §65 punto 1) abre un hueco **permanente** y es una **capacidad concedida hoy** al
  rol de la aplicación. Su mitigación cuesta **una batería completa**, así que **se agrupa con otra migración del
  diario** —la de `external_account_unlinked` de P6 es la candidata— en vez de ir sola.
- **Para P4, antes de implementar:** el `ON CONFLICT DO NOTHING` de ADR-0044 §6.3 **parece inalcanzable**; hay que
  decidirlo explícitamente en vez de descubrirlo implementando.
- **Para P2b, de la auditoría:** nunca pasar el DSN a `pg_dump` (pondría la contraseña en la línea de órdenes);
  `PGPASSWORD` en un `env=` mínimo o un `.pgpass` `0600`; escribir los artefactos con **modo explícito `0600`**; y
  validar el destino (absoluto, fuera de `/data`, escribible).
- **El `0700` del destino** se cumple por construcción **sólo** en el volumen gestionado por Docker; en una carpeta
  del anfitrión manda el permiso de esa carpeta, y hay que **decírselo al owner** cuando se le ofrezca el disco
  externo (ADR-0044 §3).
- **Tres mediciones siguen pendientes:** cuánto tardan de verdad los ~972 MB de ficheros; qué hace una restauración
  con un volcado **más nuevo** que el código; y una restauración completa de ficheros con los servicios parados.
  Más el caso del *bind* en Windows (medición 6).

## 7. Commits de la jornada, por si hay que rastrear algo

`52d00194` (batería de P1 verde) · `689cf39a` (tres suposiciones cerradas y P2 partida en cuatro) ·
`eaa221ca` (revisión y auditoría de la 0075) · `674e1ecf` (ensanchar el disparador es seguro) ·
`c7859cab` (P2a) · `6f27aafc` (la 0075 cumple su requisito escrito) · `b2e477b2` (el manifiesto, fijado) ·
`29d1a1b0` (D-387) · `ff1423c5` (el rol abría un camino al superusuario: descartado) ·
`1d8f2f6c` (el `0700` sólo alcanza al volumen) · `7a159ffc` (paquete del cliente y UID, decididos) ·
`20b1ab68` (los seis hallazgos de P2a, cerrados) · `68352d87` (imagen determinista) ·
`38c4af6b` (prueba que vigila el Dockerfile).
