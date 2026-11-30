# M25 · P9 — Caminos de pérdida y restauración histórica (ficha de implementación)

Escrita el **2026-11-25**, tras cerrar P8 y **antes** de encargar nada. Lo que sigue sale de una exploración del
código hecha hoy; cada afirmación lleva su `fichero:línea` para que ningún agente la re-derive, que es la causa medida
de los encargos que se quedan sin turnos.

P9 es **lo último de M25**. Sin ella, los tres casos de ADR-0004 §8.7 dejan a Melora **fallando cerrada sin salida**:
el servidor no arranca y no hay orden con la que desatascarlo.

## 0. Dos hechos que cambian el alcance, medidos antes de planificar

### 0.1 P9 NO lleva migración

Esto importa porque el owner está en **0074** con trece migraciones por entrar, y una más significaría otra batería
completa de ~2 h.

- El único tipo de registro del diario que P9 produce es **`tombstones_overridden`**, y **ya existe**: declarado en
  `platform/security_journal/format.py:56` y en las migraciones `0056:52` y `0087:54`, clasificado como expansivo en
  `writer.py:96`, con su `CHECK` ya puesto y **su lector ya escrito** (`reconcile.py:44,129,164-176`).
- Un tipo **nuevo** del diario **sí** exigiría migración (`ck_security_journal_entry_kind`, `0056:87`, reemplazado por
  `0087`). **P9 no necesita ninguno**, y conviene decir por qué: el ADR pide que `--accept-journal-loss` sea
  **«auditado»**, no «anexado al diario», y lo mismo valen `rebuild-from-db` y la importación. **Un apunte de
  auditoría basta, y `audit_event.action` es texto libre.**
- Confirmado por segunda vez: el único `CHECK` sobre una columna `action` del esquema está en `lastfm_love_queue`
  (`0045:195`), o sea **otra tabla**; `0016:341` dice literalmente que `audit_event.action` es texto libre a
  propósito. **Valores nuevos de `AuditAction` no necesitan migración.**

**Si alguna pieza acaba necesitando un tipo de diario nuevo, PARA y pregunta**: deja de ser una pieza y pasa a ser una
decisión del owner, por el coste de la migración.

### 0.2 `melora restore` bloquea el nombre que el ADR fija

El ADR escribe literalmente `melora restore historical --ignore-tombstones`. Pero hoy `restore` es un **parser hoja
con un posicional** (`entrypoints/cli.py:81-86`: `restore` + `backup_directory` + `--yes`), así que
`melora restore historical` parsearía **`historical` como el directorio de la copia** y restauraría de una ruta
inexistente.

Y hay un segundo amarre: `docker-compose.yml:332-352` define el servicio `restore` con
`entrypoint: ["melora", "restore"]`, que **ya ata el subcomando**.

**Decisión mía: la orden nueva es `melora restore-historical`, un subcomando propio, y NO se reestructura `restore`.**

Escribí primero lo contrario —convertir `restore` en un grupo, como ya son `artists`, `lastfm` y
`personalization`— y lo cambié al medir lo que costaba:

- Obliga a cambiar **una orden peligrosa que hoy funciona y está probada** (`tests/unit/test_restore_command.py`),
  más el servicio de compose, más su documentación.
- Y lo que se gana es **un espacio en vez de un guion**. El ADR escribe `melora restore historical`, pero lo que ese
  ADR decide es **el comportamiento y la autoridad** —sólo por consola, con los servicios parados, bandera explícita,
  `instance_id` tecleado—, y eso se cumple igual.

**El matiz que acepto al decidirlo:** el ADR lleva ese nombre escrito literalmente, así que la ficha se desvía de él
en un carácter y queda dicho aquí en vez de quedar implícito. **Si el owner prefiere el nombre del ADR, se
reestructura**; es media hora y no cambia nada de lo demás.

**Argumento que además lo hace preferible, no sólo más barato:** las dos órdenes **no son variantes una de otra**.
`restore` restaura una copia; `restore-historical` es una **anulación de la reconciliación** que se anexa antes de
ella. Meterlas bajo un mismo grupo insinúa que son alternativas, y no lo son.

### 0.3 BLOQUEO: dos agujeros de mi propio diseño, encontrados al intentar usarlo (2026-11-25)

Los encontró la pieza siguiente al intentar llamar a S1, y los he medido yo. **Nada de esto es una esquina: invalida
el diseño en el caso general.**

**Hecho 1: el tombstone del candidato NUNCA está en la base restaurada.** El borrado **elimina** la fila de `app_user`
(`0064:219`). Así que un candidato a resucitar —una fila de `app_user` que **existe** en la base restaurada y casa con
un `user_deleted` del diario— tiene su borrado **necesariamente posterior a la copia**: si fuera anterior, la copia no
tendría esa fila. Y el paso 3 es quien inserta esos tombstones, **con los valores del diario**.

**Consecuencia, y es dura:** la comprobación que hice estructural en S1 —que todo digest del payload exista en
`user_tombstone`— **rechaza todas las invocaciones reales**, no sólo un caso. Y `security_journal_entry.tombstone_id`
tiene **clave ajena no diferida** a `user_tombstone.id` (`0056:78-83`), así que la base rechazaría también el sujeto.
**Las 24 unitarias de S1 pasan porque su doble lleva una `user_tombstone` con filas que en ese estado no pueden
existir: batería vacua.**

**Hecho 2: la autoridad es el diario, no la base.** El `payload["tombstone"]` de cada `user_deleted` lleva **`id`,
`subject_digest`, `digest_key_version`, `pseudonym` y `deleted_at`** (`reconcile._tombstone_values`). O sea que el diario
—encadenado por hash y verificado con el punto de control— **tiene todo lo que hace falta**, incluido el identificador,
y el paso 3 construye las filas de la base **a partir de él**. Puse al productor a leer de una fuente **más débil y
a veces vacía**.

**Agujero 2, distinto y también mío: §2 dice que «los pasos 3 a 7 excluyen solos a los resucitados», y eso los deja
ACTIVOS.** Quien desactiva es el paso **4A** (`contain_resurrected_identities`), así que si el candidato queda
excluido **nadie lo desactiva**, y D-93 exige que vuelvan **desactivadas**. Traté la exclusión como si fuera
suficiente y resuelve media cosa.

**Y queda una restricción sin medir que puede decidirlo todo:** en ese estado el fichero del diario y el espejo de la
base **no están al día uno con otro**, y `stage` toma la generación **del contador de la base**. Si no se puede anexar
ahí, validar contra el diario tampoco sirve y lo limpio es **devolver `writer.py` a como estaba antes de S1**.

### 0.4 RESUELTO con la medición M1 (2026-11-25): la línea nace en el FICHERO

M1 reprodujo el escenario real y contestó las cinco preguntas. **Las dos que deciden:**

- **El tombstone del candidato no está antes del paso 3**: 0 filas. Confirmado.
- **La base va por DETRÁS del fichero**: contador **195**, cola del fichero **197**.
- **Y la decisiva:** tras el paso 3 `stage` **sí** funciona, pero **`flush` falla con las dos políticas**, porque el
  override ocupa la generación H+1 de la base y **esa generación ya existe en el fichero con otra línea**. Con la base
  por detrás, **cualquier** anexo por el espejo colisiona. `ServiceFlush` da «el diario va por delante del espejo» y
  `ReconciliationFlush` da «la línea del diario de una pendiente no coincide con la fila».
- **Y la cuenta queda `active`**, no `disabled`. El agujero 2 confirmado tal cual.

**El diseño correcto estaba en el código desde el principio, y no lo vi:** `reconcile._replayed_tombstone_id`
devuelve el identificador **sólo** para `user_deleted`; para cualquier otro tipo devuelve `None`.

> **Nota de método, que me ha costado dos citas falsas hoy:** en este fichero las referencias van por **símbolo** y no
> por número de línea. `reconcile.py` se movió **dos veces** en una hora, así que cité `:474-475` cuando ya estaba en
> `:559` y `:326-342` cuando ya estaba en `:411`. Una cita por línea a un fichero que se está editando **nace
> caducando**; el nombre de la función no. O sea que la reproducción del **paso 8** mete un `tombstones_overridden` en el espejo con `tombstone_id` NULL,
y **la clave ajena no estorba por ese camino**.

**Luego la línea del override NACE EN EL FICHERO**, bajo el cerrojo exclusivo, y llega al espejo por la reproducción
del paso 8. `stage` era la herramienta equivocada, y por eso `writer.py` ha vuelto a como estaba.

Esto explica además las tres pistas que no supe leer: que el consumidor estuviera escrito y el productor no, que
`_replayed_tombstone_id` filtre por tipo, y que `ReconciliationFlush` tolere «fichero por delante del espejo».

**Lo que sobrevive de S1 y es correcto:** `plan_overridden_records`, puro, que pide tripletas
`(id, subject_digest, digest_key_version)` — **exactamente** lo que lleva el `payload["tombstone"]` de cada
`user_deleted`. Y su prueba de ida y vuelta, que **ya escribía la línea directamente en el fichero**.

**La propiedad que sí se puede imponer, y donde:** todo digest superado —del sujeto y del payload— tiene que ser el de
un `user_deleted` que devuelve `read_effective_records`, y lo comprueba **la única función que escribe la línea**. La
consola pasa **generaciones o identificadores del diario, nunca digests**.

**Y el agujero del `disabled` lo cierra la orden, no la reconciliación:** si los pasos 3 a 7 excluyen al resucitado,
el 4A no lo desactiva, así que **`restore-historical` lo deja `disabled` y sin sesiones por su cuenta** (D-93), y hay
que comprobar que el **4B no lo vuelve a activar**.

> **Cambio de invariante:** que esta línea nazca en el fichero y no en el espejo **contradice el escritor único tal
> como lo cuenta ADR-0039 §6**. Va anotado en **ADR-0044**, no sólo aquí, porque es una decisión de arquitectura y no
> un detalle de la pieza.

**Y el PASS de la auditoría de S1 era sobre un diseño que no sobrevive**, así que el diff que lo sustituya **se vuelve
a auditar**. Si la línea acaba naciendo en el fichero y no en el espejo, eso **cambia un invariante de ADR-0039** y se
anota en ADR-0044, no sólo aquí.

### 0.5 Pendiente del siguiente encargo, de la auditoría de P9 (2026-11-25)

Dos cosas de texto en `cli.py` que no entraron en el encargo que lo estaba tocando. **Anotadas para no perderlas**, no
descartadas:

1. **El texto de confirmación dice menos de lo que §8.6 exige.** Hoy avisa de que la auditoría conservará la
   **identidad real** de la cuenta resucitada. Pero resucitar también **devuelve del volcado todo lo que la purga
   habría borrado de esa persona**: su vínculo de Last.fm y el material de sesión asociado, sus credenciales y su
   historial. Son datos de alguien que pidió que se le borrara. §8.6 pide que el texto lo diga **sin eufemismos**, y
   hoy se queda en la mitad.
2. **Un `{exc}` sin acotar.** La rama que informa de que no se puede leer el estado interpola la excepción entera, y
   los mensajes de `ConfigurationError` del llavero **no están auditados**: si alguno nombra una ruta o un valor de
   configuración, se imprime. El resto del camino ya imprime **sólo la clase**, con su motivo escrito. Que ése haga
   lo mismo.

**De la revisión, y el primero NO es prosa:**

3. **La aserción 2 de la prueba de aceptación pasaría igual si el arreglo no funcionara.** Afirma que la cuenta acaba
   `disabled`, pero **la propia orden ya dejó la fila así antes** de reconciliar, y en ese escenario nadie la
   reactiva salvo el 4B. O sea que el fallo que se quiere evitar lo cubre la **unitaria**, no la aceptación — y el
   comentario de la aceptación sugiere lo contrario. **Arreglo:** poner la fila en `active` **antes** de reconciliar,
   para que lo único que pueda dejarla `disabled` sea el 4B aplicando la línea del diario. Entonces la aserción
   protege de verdad.
4. **Falta `_require_same_instance` en el camino nuevo.** `flush` sí lo aplica; la primitiva del fichero sólo exige
   que la cola tenga `instance_id`. Con el volumen de instancia equivocado se anexaría **a un diario ajeno**. Falla
   cerrado después (S4 al arrancar), pero el único punto donde el fichero se escribe fuera de `flush` debería llevar
   la misma guarda.
5. **La guarda de «servicios parados» es TOCTOU de duración humana.** Se comprueba **una vez**, antes de tres
   preguntas interactivas, y entre la respuesta y los efectos pueden pasar minutos. Y el docstring del productor
   afirma que la ventana entre leer los vigentes y tomar el cerrojo «no existe en la práctica» **porque** los
   servicios están parados — premisa que esa guarda deja de sostener. **Arreglo:** repetir el recuento justo antes de
   los efectos.
6. **`plan_overridden_records` dice «hoy no tiene ningún llamador»** y lo llama el productor cuarenta líneas más
   abajo. La escribí al retirar la mitad vieja y **se quedó falsa dentro de la misma hora**.
7. **El `payload` de la línea `user_disabled` dice `{"via": "admin"}`** y no la escribió ningún admin. El campo es
   libre y nadie lo consume, pero **el diario es el registro forense** y ahí miente. Debería ser
   `{"via": "restore_historical"}`.
8. **Tres restos de encargo en docstrings**, todos ciertos cuando se escribieron y falsos ahora: «esta orden, por
   ahora, sólo lee», «S2b debe reutilizar esta función», y que un fallo de lectura salga **1** cuando el error al
   contar conexiones devuelve **2**.
9. **§8.6 sigue escribiendo `melora restore historical`** con espacio, y el código implementa `restore-historical`.
   §0.2 justifica el cambio; el ADR no lo recoge.
10. **§8.6 promete que una cuenta resucitada que se vuelva a eliminar «reutiliza su seudónimo», y probablemente es
    falso** (inferido por la revisión, no medido): el borrado genera siempre uno nuevo, y tras el override la fila de
    `user_tombstone` **no existe** —la aceptación lo afirma—, así que no hay de dónde reutilizarlo. **Hay que medirlo**
    antes de cerrar P9: o la frase del ADR es inexacta, o falta trabajo. Hoy ninguna prueba lo cubre.

### 0.6 Límite conocido que queda abierto a propósito (2026-11-25)

**El recuento de «servicios parados» se repite justo antes de los efectos, pero queda fuera de la transacción**, así
que entre ese recuento y el anexo hay una ventana de **milisegundos**. Lo declaró el propio agente que la cerró en lo
demás, y tiene razón: **cerrarla exigiría un cerrojo a nivel de base**, y no lo vale.

**Por qué se acepta, dicho con su alcance:** la ventana pasa de *minutos de lectura humana* —tres preguntas
interactivas— a *milisegundos de ejecución*. Eso no es cerrar el agujero; es reducirlo cuatro o cinco órdenes de
magnitud. Y el daño requiere que `api` arranque **exactamente** en ese instante, con los servicios que el operador
acaba de confirmar parados.

**Lo que NO se puede decir, y antes se decía:** que la ventana «no existe». El docstring del productor lo afirmaba
apoyándose en esta guarda, y era una promesa más fuerte que el código. Ahora dice que es inocua **mientras no haya
escritor concurrente**, y que esa premisa la sostiene la comprobación de la consola.

**Y una hipótesis que la auditoría dejó como tal, no como hallazgo:** `write_account_status` es un `UPDATE` crudo sin
las reglas de `user_status_change._denial` —por ejemplo «no desactivar al último Owner»—. Para que la orden lo
desactivara haría falta que ese Owner fuese candidato, y el replay de `owner_transferred` del paso 4B reasigna la
propiedad en el escenario plausible. **Queda como hipótesis**: si alguien la convierte en alcanzable, es un hallazgo.

### 0.7 Requisitos que deja el motor de la reconstrucción (2026-11-26)

El motor de `rebuild-from-db` está entregado (`platform/security_journal/rebuild.py`). Deja **dos requisitos** para
las piezas que vienen, los dos medidos por el agente que lo escribió:

1. **El mensaje no puede acusar de manipulación algo que puede ser un vaciado interrumpido.** La reconstrucción sólo
   toma filas con `journaled_at`; incluir las pendientes las duplicaría en el vaciado siguiente. La contrapartida es
   un caso límite: si un vaciado murió **entre escribir la línea y marcarla**, el punto de control puede ir una
   generación por delante de lo que el espejo da por anexado, y eso **falla cerrado como «cola truncada»**.

   **El fallo cerrado se queda** —«no saber es no arrancar» es la disciplina de todo este subsistema—, pero **el texto
   de la orden de consola tiene que nombrar las DOS causas posibles**: manipulación del espejo **o** un vaciado
   interrumpido. Hoy sólo sugeriría la primera, y eso manda al operador a buscar un atacante donde puede haber habido
   un corte de corriente. Es exactamente la clase de defecto que M25 ha corregido cinco veces: *el estado existe en el
   código y no llega al mensaje*.

2. **La parte asíncrona no tiene prueba.** El núcleo síncrono cubre todo menos **la lectura de la base**: la consulta
   y el `connect()` **no se han ejecutado nunca**. Es trabajo de la pieza de integración, y hasta entonces esa
   consulta es código **sin probar**, no código probado por el núcleo.

### 0.8 Lo que el ADR ya especifica de `--accept-journal-loss` (leído el 2026-11-26)

Salió al leer entero el punto 8 de la decisión 7 para resolver otra cosa, y **ahorra diseñarlo**. El punto 8 fija los
tres casos del punto de control contra la cola del diario:

- **Ausente**, de otra instancia, o con una `key_version` que el llavero no tiene: si hay una exportación importada
  con su **MAC válido**, ese MAC **hace de punto de control**, y al terminar la reconciliación el vivo se
  **resiembra**. Sólo sin ninguno de los dos se falla cerrado.
- **Por detrás** de la cola: se tolera **si el tramo que falta verifica contra filas del espejo** con `journaled_at`
  no nulo, y entonces se reescribe hacia delante.
- **Por delante** de la cola: *«es el truncamiento contra el que existe ⇒ **fallo cerrado**, y la salida explícita es
  `--accept-journal-loss` (auditado), que reconoce que hay borrados que no se pueden conocer. **No se abre por tiempo
  ni por reintentos**»*.

**O sea que `--accept-journal-loss` cubre exactamente el caso «punto de control por delante de la cola».** Y hay un
dato que el operador puede recibir y hoy no recibe: **la diferencia de generaciones entre el punto de control y la
cola es el número de registros que se han perdido**. Decirle «faltan N» es muy distinto de decirle «falta algo».

### 0.9 Tres medidas antes de encargar S5b, y las dos decisiones que salen (2026-11-26)

Las tres salieron de revisar el diseño de la orden de importar **antes** de escribirla, y las tres se midieron
leyendo producción, no infiriendo.

**M-1. El despacho manda toda la familia `journal` a reconstruir.** `cli.py` despacha
`if args.command == "journal": return _journal_rebuild_from_db(settings)`, sin mirar `args.journal_command`. Hoy
**no** es un defecto porque sólo existe un subcomando; lo es **en el momento en que entra el segundo**, y entonces
`melora journal import-…` reconstruiría desde el espejo, que es justo la operación incorrecta en este escenario (la
base es una restauración). Se arregla despachando por `args.journal_command`, con una prueba por subcomando de que
llega a su manejador. Contraste medido: el bloque `lastfm` **sí** despacha por `args.lastfm_command`
(`dismiss-purge-notice` va aparte, antes de cargar la configuración), así que el patrón correcto ya existe al lado.

**M-2. BLOQUEA: el punto de control sobrevive y puede ir por delante de lo importado.** `classify_checkpoint`
devuelve `TAIL_TRUNCATED` en cuanto `checkpoint_generation > last_file_generation`, y el punto de control vive en el
volumen **`keyring`**, no en `instance`: en el escenario de esta orden —se perdió `instance`— **sobrevive**. O sea
que no es un caso raro: es el caso **normal** siempre que la exportación aportada sea anterior al último vaciado.

Consecuencia de diseño: `import_journal_export` **no recibe `checkpoint_file`** y `require_destination_is_empty`
hace la escritura de **un solo uso**. Tal cual, la orden escribiría, auditaría y diría «arranca los servicios»; el
arranque se negaría con `tail_truncated`; y el operador **no podría reimportar** una exportación mejor, porque el
destino ya no está vacío. Así que **la comparación va antes de escribir**, dentro del motor (que es el único sitio
que valida, y `rebuild.py` ya recibe `checkpoint_file`: la simetría apunta ahí). Tres casos:

- punto de control **ausente o no usable** → se sigue. Es el caso de la máquina limpia de la decisión 8, y el MAC de
  la exportación hace de punto de control. **No es un rechazo.**
- usable y **por delante** de la cola de la exportación → **se rechaza sin escribir nada**, diciendo cuántas
  generaciones faltan (`G − F`, el dato de §0.8) y que por tanto esa exportación **no es la más reciente**. Si no
  existe otra más nueva, esa es la puerta de `--accept-journal-loss`, que **aún no existe**: el mensaje la nombra
  como pendiente, no como disponible.
- usable y **por detrás o igual** → se sigue; el arranque valida el tramo.

**M-3. NO bloquea: un diario importado por delante del espejo reconcilia, no resucita en silencio.** Era la duda
seria, porque `verify_journal_against_mirror` **tolera a propósito** el diario por delante del espejo (lo dice su
docstring: «no volver a meter ese rechazo»), y el marcador `restore-pending` vive en el volumen `instance`, o sea
que **se perdió con el diario**. Si la compuerta dependiera del marcador, el arranque habría seguido sin reconciliar
y las cuentas borradas después de la copia habrían vuelto **sin aviso**. Medido: no depende. La señal S2 de
`evaluate_restore_gate_readings` salta por **comparación de generaciones** (`mirror_generation <
journal_last_generation`), independiente del marcador, y devuelve `RECONCILIATION_PENDING`. Sólo cambia **el texto
final** de la orden, que debe decir que el próximo arranque reconciliará.

**Decisión 1: la orden NO exige la copia entera.** `validate_backup` comprueba también el `sha256` del volcado, y la
exportación más reciente puede vivir precisamente en la copia **cuyo volcado no sirve** — que es el motivo por el que
se restauró una anterior. Exigir la copia entera rechazaría justo el caso para el que la orden existe. Se valida
**sólo el manifiesto y el fichero del diario** (forma, ruta relativa y `sha256` declarado), con un punto de entrada
público que compartan `validate_backup` y la orden, en vez de duplicar la comprobación.

**Decisión 2: S5b son dos piezas, no una.** M-2 obliga a tocar el motor, así que: **S5b-1** el motor y sus
unitarias; **S5b-2** la orden de consola, el arreglo del despacho y el apunte de auditoría. Van en **secuencia**,
porque la segunda depende de la firma que cambia la primera.

### 0.10 La causa benigna del mensaje existe, pero no por el motivo que escribí (2026-11-26)

La revisión de P9 puso en duda la causa (2) de `_CHECKPOINT_MISMATCH_CAUSES` —la que ofrece al operador una
explicación **benigna** de un punto de control que no cuadra— y pidió medirla antes de dejarla, porque si fuera
falsa el mensaje sería **infra-alarma**: le daría una salida tranquilizadora a algo que sólo podría ser
manipulación. Pidió la medición sin afirmar que fuera falsa, que es la forma correcta de plantearlo.

**Medido: la causa existe. Pero mi explicación era incompleta y la objeción también.**

- Yo escribí que «un vaciado interrumpido entre escribir la línea y marcarla deja el punto de control una
  generación por delante». La interrupción **por sí sola** no adelanta el punto de control: cuando se corta, el
  punto de control se queda donde estaba.
- La objeción fue que `_window_is_attested` sólo contrasta filas con `journaled_at` **no nulo**, así que una línea
  sin marcar no debería quedar avalada. Eso describe mal lo que hace la función.
- Lo que de verdad pasa está en el comentario de `_READ_JOURNALED_WINDOW_SQL` y en el docstring de
  `_window_is_attested`: **las generaciones sin fila se omiten**, no bloquean. Y lo que el punto de control firma es
  **la cola del fichero** (`tail.last_generation`), no la ventana contrastada. Así que el **siguiente** vaciado toma
  el cerrojo, lee la cola —que incluye la línea sin marcar—, contrasta la ventana (donde esa generación se omite) y
  **firma incluyéndola**.
- Y la reconstrucción sólo toma filas **marcadas**. Si el volumen `instance` se pierde en esa ventana, el fichero
  reconstruido llega a `G − 1` y el punto de control dice `G`: `JournalCheckpointMismatch` **sin que nadie haya
  manipulado nada**.

**Qué cambia:** el mensaje al operador se queda, porque dice la verdad; lo que hay que corregir es la **explicación**
de por qué, aquí y en el propio mensaje. No es «se interrumpió entre escribir y marcar», es «se interrumpió ahí **y
luego un vaciado posterior firmó la cola**, que es legítimo porque las filas sin marcar se omiten del contraste».

**Y la lección, que es la de siempre con otra cara:** la objeción y mi frase original fallaron en el mismo punto —las
dos supusieron que el contraste de la ventana *exige* la fila— y ninguna de las dos lo había leído. Omitir no es
exigir.

### 0.11 MEDIDO Y ABIERTO: la línea que anula un borrado puede nacer en el espejo por SQL (2026-11-26)

La auditoría de P9 recomendó, **antes de cerrar**, comprobar los permisos reales: si `melora_app` pudiera insertar en
`security_journal_entry`, el camino «la línea nace en el espejo» existiría **por debajo** de la guarda de Python de
`stage()`. Lo medí contra `melora_ci` (nunca `melora`), en transacciones revertidas. **El resultado es peor de lo que
la auditoría planteó como hipótesis, y es mío, no suyo: el camino está abierto.**

**Lo que hay, medido:**

- `melora_app` tiene `INSERT` en `security_journal_entry` y `UPDATE` **por columna** en
  `security_journal_state.journal_generation` y en `security_journal_entry.journaled_at` (no en `payload`). O sea que
  el modelo de permisos es fino, y eso está bien hecho.
- Hay **tres disparadores** que imponen los invariantes en SQL, y son la defensa de verdad:
  `security_journal_state_guard` (el contador sólo sube **exactamente +1**, R-1),
  `security_journal_entry_insert_guard` (`INSERT` sólo con `generation = journal_generation` y `journaled_at` **nulo**,
  R-2) y `security_journal_entry_update_guard`.
- `ck_security_journal_entry_kind` **admite** `tombstones_overridden`, porque es una clase legítima del fichero.

**Y encadenando sólo pasos permitidos, desde el rol de la propia API:**

1. `UPDATE security_journal_state SET journal_generation = journal_generation + 1` → **permitido** (es +1).
2. `INSERT` de un `tombstones_overridden` en esa generación, con un `subject_digest` de 32 bytes y
   `digest_key_version` → **permitido** (cumple R-2 y los seis `CHECK`).
3. `UPDATE ... SET journaled_at = now()` → **permitido**.

Resultado: **una línea de anulación de borrado nace en el espejo**, que es exactamente lo que ADR-0044 decisión 9
declara imposible. La guarda de `writer.stage()` no se rodea: se **ignora**, porque es Python y esto es SQL.

**CORRECCIÓN (misma sesión): escribí dos frases que prometían de más, y las dos eran mías.**

**Primera: dije «por sí sola, nada», y lo contradice código que yo ya había leído.** Con la fila **marcada**, el
espejo pasa a tener un `max_journaled_generation` por encima de la cola del fichero, y
`verify_journal_against_mirror` **niega el arranque**. O sea que la variante de los tres pasos no es silenciosa: es
una **denegación de servicio** que además deja una trampa armada para la reconstrucción.

**Segunda, y es la que importa: hay una variante SIN el paso 3 que es mucho peor, y no necesita P9 para nada.**
Medido en `writer._append_pending`: lee las filas **pendientes** y las convierte en líneas con
`build_line_from_mirror_row` **sin filtrar por `kind`**. Así que una fila forjada que se deje **pendiente** (pasos 1
y 2, sin marcar) la anexa **el vaciado periódico normal** al diario **vivo**, encadenada y con su hash correcto. No
hace falta perder el diario, ni que el operador ejecute nada, ni que nadie reconstruya: la anulación del borrado
entra por la puerta de servicio y **surte efecto**. Eso sube la gravedad: la guarda de `stage()` es lo único que lo
impide, y es Python.

**Tercera: mi remedio era malo y habría roto el paso 8.** Propuse que el disparador de `INSERT` rechazara la clase
`tombstones_overridden`. Medido: el disparador prohíbe `journaled_at IS NOT NULL` en `INSERT` **para todos, incluido
el propietario**, así que el paso 8 (`replay_journal_into_mirror`) inserta **pendiente y luego marca**
(`_REPLAY_INSERT_SQL` con `journaled_at NULL`, después `_REPLAY_MARK_JOURNALED_SQL`). Un rechazo por `kind` a secas
habría tumbado la reconciliación. «Sin falsos positivos» era exactamente la clase de frase que llevo todo el día
cazando en otros.

**El remedio correcto es en Python, sin migración, y lo prueba un comentario del propio paso 8:** *«La línea YA está
en el fichero: sin esto el vaciado la vería pendiente y la anexaría otra vez.»* De ahí sale el invariante verdadero:
una fila legítima de `tombstones_overridden` en el espejo **siempre corresponde a una línea que ya está en el
fichero**, porque nació allí. Luego en `_append_pending`, una fila pendiente de esa clase que caiga **por encima de
la cola del fichero** —la que se **anexaría**— sólo puede ser forjada: **fallo cerrado ahí**. Las filas del paso 8
caen por debajo de la cola y se **marcan**, que es la rama que ya existe, así que no hay falso positivo. Y la ventana
entre el `INSERT` y el `UPDATE` del paso 8 va dentro de **una transacción**, así que ningún vaciado concurrente la
ve.

El endurecimiento del disparador puede ir **además**, pero condicionado a lo que el paso 8 necesita, no por `kind` a
secas; y ya no es la defensa principal.

**La lección de método:** la auditoría no midió esto, lo **pidió**, y acertó al pedirlo. Y mis dos primeras
mediciones fueron falsas por mis propios datos —`table_privileges` no ve los permisos por columna, y
`repeat('ab',32)::bytea` da 64 bytes y no 32—, así que las dos primeras respuestas fueron «denegado» por motivos que
no eran el permiso. **Un «denegado» hay que leerlo hasta saber quién lo deniega.**

### 0.12 No son cuatro órdenes: son TRES y una bandera (2026-11-26, leído en ADR-0004 §8.7)

Toda esta ficha —y el documento de relevo— contaba «las cuatro órdenes». **Medido leyendo la tabla de §8.7: son
tres.** `--accept-journal-loss` no es una orden: es la **bandera del escenario de importar**, y la tabla lo dice en
la fila del caso «se pierde el volumen `instance` **y** se restaura un volcado antiguo»: el operador aporta la
exportación de la copia más reciente que tenga, los borrados posteriores **no se pueden conocer**, y Melora
*«sólo puede obligar a reconocerlo de forma explícita (`--accept-journal-loss`, auditado)»*.

**Consecuencia que cambia cómo se cuenta el progreso:** importar **sin** esa bandera **no es todavía una salida**,
porque el punto de control por delante de la exportación es el caso **normal** (§0.11 y la validación 7 del motor).
O sea que la orden de importar y su bandera son **una sola pieza funcional**, y no se puede anunciar «importar está
hecho» hasta que la bandera exista.

**Y la tabla tiene una TERCERA fila que no estaba en el plan:** *«se pierde el volumen `instance` y **no queda
ninguna** exportación»* → *«igual que el caso anterior con J_max = H_db: todo borrado posterior al volcado resucita
tras el reconocimiento explícito»*. Ese camino **no existe hoy en ningún sitio**: no es importar (no hay nada que
importar) y no es `rebuild-from-db` tal como está, porque esa orden exige declarar que la base **no** se restauró —
aquí sí se restauró—. Hace falta decidir si es una bandera más de `rebuild-from-db` con la declaración **inversa**, y
eso es una decisión de diseño, no una tarea.

**Por qué importa para el rechazo de §C1:** la guarda que rechaza `rebuild-from-db` cuando hay señales de
restauración es correcta, pero **las dos salidas a las que debería remitir están pendientes**, así que su mensaje
tiene que nombrarlas como tales y no prometer una orden disponible.

### 0.13 La bandera existe y NO hace lo que el ADR dice que hace (2026-11-26, medido por un agente)

Lo midió el agente que construyó la orden de importar, al negarse a escribir una frase que yo le había **autorizado**
—que `--accept-journal-loss` ya estaba «disponible» como salida—. Fue a comprobarlo antes de escribirlo y encontró
que habría sido falso:

**`--accept-journal-loss` NO salta el rechazo del punto de control por delante.** El rechazo sale de
`_require_export_accepted_by_checkpoint`, y ocurre **con o sin la bandera**: si el punto de control firmado atestigua
una generación mayor que la última de la exportación, el motor rechaza antes de escribir. La bandera sólo reconoce
el **límite de frescura**.

**Y eso deja a P9 sin cerrar en su propósito.** ADR-0044 decisión 7 punto 8 dice del punto de control **por
delante**: *«es el truncamiento contra el que existe ⇒ **fallo cerrado**, y la salida explícita es
`--accept-journal-loss` (auditado), que reconoce que hay borrados que no se pueden conocer»*. Y §8.7 lo repite para
el escenario de importar. O sea que **la bandera es, por especificación, la salida de ese caso exacto** — y ese caso
es el **normal** (§0.11: el punto de control sobrevive en el volumen `keyring`, así que casi siempre va por delante
de una exportación anterior).

Dicho de otra forma: hoy, el operador con el escenario **más probable** de todos —volumen perdido, base restaurada,
una exportación de hace unos días— **sigue sin poder arrancar**, que es justo lo que P9 existe para arreglar.

**Lo que falta, y tiene dos mitades, porque escribir no basta:**

1. **Que la bandera permita escribir** cuando el punto de control va por delante, y que la **diferencia de
   generaciones** —el número de registros perdidos, §0.8— quede en el mensaje **y en el apunte de auditoría**. Es el
   reconocimiento que el ADR exige, y el dato que convierte «falta algo» en «faltan N».
2. **Que el punto de control viejo deje de negar el arranque.** Si se escribe un diario más corto y se deja el punto
   de control atestiguando la cola anterior, el arranque se niega con `TAIL_TRUNCATED` y **el operador se queda
   igual, pero habiendo gastado su exportación** (la escritura es de un solo uso). La decisión 7 punto 8 ya dice
   cómo: con una exportación importada y su **MAC válido**, *«ese MAC hace de punto de control, y al terminar la
   reconciliación el vivo se resiembra»*. Hay precedente de mecanismo en `checkpoint._set_aside_unverifiable`, que
   **conserva como prueba** un punto de control antes de reemplazarlo: apartar y no borrar.

**La lección de método, que es la tercera igual hoy:** el agente **no escribió la frase falsa que yo autoricé**. Fue
a medirla primero. Mi autorización estaba basada en que la bandera «ya existe», y existir no es cubrir. Una frase que
promete una salida que no funciona es peor que la frase anterior, que al menos decía la verdad («aún no está
implementada»).

#### 0.13.1 Las dos mediciones que había que hacer antes de encargarlo (2026-11-26)

Las dos podían **tumbar** la mitad 2 antes de escribir una línea, así que van aquí para que nadie las repita:

1. **¿Puede el contenedor que corre `melora journal …` escribir en el volumen `keyring`?** **Sí.** `api` monta
   `keyring:/keyring` **con escritura** (`docker-compose.yml:303`). El servicio `restore` lo monta **`:ro`**
   (`:351`) y el `worker` también (`:426`), pero el `restore` tiene el entrypoint clavado en `melora restore`
   (`:338`), así que **no es el camino de esta orden**: la orden se corre como un contenedor suelto de `api`.
   Si la respuesta hubiera sido `:ro`, **apartar el checkpoint sería imposible** y la mitad 2 habría necesitado
   otro diseño.
2. **¿Hace falta una primitiva nueva para resembrar?** **No.** `write_checkpoint` se niega si el checkpoint
   **presente** va por delante (`checkpoint.py:249-251`), pero con el destino **ausente** `_read_valid_checkpoint`
   da `None` y `contrasted_after=0` pasa la comprobación de `:243`, así que **escribe**. O sea que apartar primero
   deja la resiembra gratis, y `sha256_at_generation` sólo se consulta cuando hay uno presente.

**Y el orden no es un detalle de implementación, es el fondo del asunto:** apartar **antes** de escribir el diario
deja al operador recuperable (un checkpoint **ausente** no niega el arranque, `checkpoint.py:78`, así que repetir
funciona); al revés —diario escrito y apartado fallido— lo deja con un diario que no arranca **y la exportación
gastada**, que es exactamente el fallo que §0.13 denuncia.

**Dos precisiones de alcance que yo había aplanado:**

- **N es un suelo, y cuenta registros del diario de cualquier clase, no cuentas.** El checkpoint puede ir
  legítimamente por detrás del fichero (`checkpoint.py:160`), así que la diferencia de generaciones es un mínimo; y
  el diario lleva varias clases de registro. §0.13 escribió «el número de registros perdidos», que promete más de
  lo que el dato puede dar.
- ~~**Un hueco que acepto por escrito:** si el apartado sale bien y la escritura falla, el operador repite, la
  segunda vez toma el camino «checkpoint ausente» y **N no llega al apunte de auditoría**; lo acepto a cambio de que
  el fichero apartado lleve la generación en el nombre.~~

  **ACEPTACIÓN RETIRADA el mismo día.** Planteé el caso como una elección entre **dos** males —auditar antes de
  escribir, o perder N— y había una **tercera** opción que no busqué: **devolver el punto de control a su sitio
  cuando el diario no llega a escribirse.**

  Y al verla aparece el daño de verdad, que la aceptación tapaba y que no es el de la auditoría: tras un apartado
  con la escritura fallida **el punto de control ya no existe**, así que el **segundo** intento del operador pasa por
  el camino «ausente» y **se salta la comprobación de frescura entera** — no contrasta, no mide N y no pide
  reconocer nada. O sea que **un primer intento fallido destruye la protección**, en silencio. Revertir el apartado
  devuelve el estado a «punto de control por delante», que es donde la bandera vuelve a exigir el reconocimiento.

  **Alcance exacto de la reversión**, porque no es «siempre»: va cuando el diario **no** se escribió —el destino
  apareció con contenido, o un `OSError` anterior al `fsync`—. Para una interrupción **cruda** hay que decidir por
  el **contenido del fichero**, porque un Ctrl-C posterior al `fsync` llega igual de crudo y revertir ahí
  **recrearía** el `TAIL_TRUNCATED` sobre un diario ya bueno.

  **La lección de método, que es la que quiero conservar:** la frase «lo acepto a cambio de» suena a decisión
  informada **precisamente cuando no se ha buscado la tercera opción**. Dos alternativas sobre la mesa no son un
  abanico: son las dos primeras que se me ocurrieron.

### 0.14 Los tres bloqueantes de la segunda pasada de las puertas (2026-11-26, verificados por mí)

Las dos puertas se adelantaron sobre el diff **ya comitado** `273386a3..a7815f17` mientras se seguía escribiendo, y
eso resultó ser la decisión correcta: encontraron tres bloqueantes **antes** de que el milestone se diera por
cerrado, y uno de ellos lo encontraron **las dos por separado**, que es la señal de que importaba.

Los tres los verifiqué yo con el código en la mano antes de encargar nada, porque un hallazgo de agente no es un
hecho hasta medirlo:

1. **La guarda de terminal (D-404) estaba puesta en UNA de las tres órdenes.** Medido:
   `_require_interactive_terminal()` se llamaba sólo en `cli.py:1062`, y los `_typed_answer` de `restore-historical`
   (`:587,596,601`) y de `rebuild-from-db` (`:821,824`) no tenían ninguna. La ficha D-404
   (`open-questions.md:4702`) nombra **las tres** declaraciones literalmente y está **decidida**, y ni el plan ni el
   documento de estado acotan la decisión a una orden: era un hueco, no un alcance.
   **Por qué bloquea:** `printf '<instance_id>\nall\nRESUCITAR TODAS\n' | melora restore-historical …` cumple la
   ceremonia entera y **resucita cuentas sin que nadie teclee nada**. ADR-0044 decisión 9 apoya su invariante en que
   *«sólo tú puedes afirmarla»*, y sin la guarda eso lo sostenía que nadie hubiera escrito el guion.
2. **Ctrl-C DESPUÉS del `fsync` deja el diario escrito, sin apunte y sin aviso.** Medido en
   `writer._write_new_journal`: el `except BaseException` que trunca cubre **sólo hasta el `fsync`**; después corre
   `on_written()` y el `finally` suelta el cerrojo con `failed=False`, así que **el fichero queda escrito**. Y el
   envoltorio `write_new_journal` convierte en `JournalWrittenButNotClosed` únicamente un **`OSError`**: un
   `KeyboardInterrupt` se propaga crudo, y en la consola ninguna de las dos órdenes del diario captura
   `BaseException` (el apunte de auditoría va bajo `except Exception`, que tampoco lo coge).
   **Por qué bloquea:** el operador acaba con el diario completo, **cero** apunte de auditoría, salida **130** y
   **ninguno** de los avisos de «NO repitas la orden / NO arranques los servicios»; y al repetir obtiene «ya existe»
   sin saber por qué. Es exactamente el agujero que `1eb0578f` ya cerró para `restore-historical` con
   `raise SystemExit(3) from None`, y que las dos órdenes nuevas no heredaron.
3. **El mensaje que niega la salida que este mismo rango implementó.** `_RESTORED_DATABASE_REFUSAL` dice
   *«Hay dos salidas y **ninguna está implementada todavía**»*, y la primera —aportar la exportación del diario de
   la copia— se implementó en `22c3fd30`, en este mismo rango. El mensaje además **no nombra la orden**.
   **Por qué bloquea:** lo lee el operador que acaba de perder el volumen, con la exportación en la mano, en el peor
   momento posible para un texto caducado. Es la undécima aparición del patrón de §100 de `improvements.md`, y la
   primera en la que la frase caducada **esconde una salida que sí existe** en vez de prometer una que no.

#### Cómo se cerraron, y lo que cada uno enseñó

- **El de D-404** se cerró poniendo la guarda en las dos órdenes que le faltaban, **justo antes de la primera
  pregunta de cada una y no antes**: así a quien le falte un requisito se le dice **ese**, y no que le falta un
  terminal. Y la prueba que vale no es «sale 2»: es que **no se llega a preguntar nada**, porque eso es lo único
  que demuestra que la guarda está donde debe. Los docstrings enumeraban el orden de guardas sin nombrarla; el
  agente lo señaló y **acertó en no tocarlo** (su encargo decía «no cambies nada más»), y lo arreglé yo.
- **El del Ctrl-C** se cerró en la consola, no en la primitiva, y la decisión interesante fue **cómo saber que el
  diario ya estaba escrito** cuando llega la interrupción. Se resolvió **consultando el fichero** (tamaño > 0) y
  **sólo tras una interrupción**, y es fiable exactamente ahí porque `writer._write_new_journal` **trunca a 0 antes
  de relanzar** cualquier fallo anterior al `fsync`: un fichero con contenido sólo puede ser uno ya sincronizado.
  Si no hay contenido **no se imprime nada** y la interrupción se relanza tal cual, porque **un aviso de «ya
  escrito» falso es un defecto igual de malo en el otro sentido**.
  El texto del aviso se extrajo a una función compartida en vez de escribir una tercera variante, que era el riesgo
  real de este arreglo (hay dos caminos que dicen lo mismo: el `OSError` posterior al `fsync` y la interrupción).
  **Y lo que esta pieza enseña sobre probarla:** una prueba que deja escapar la interrupción **aborta la sesión de
  pytest**, así que el rojo de la mutación se manifiesta como un `!!!! KeyboardInterrupt !!!!` y no como un `FAILED`
  — es la forma que tiene el 130 de escaparse, y es la razón de desarrollar estas pruebas **aisladas por id**.

**Lo no bloqueante de esta pasada está en `improvements.md` §106**, con su motivo — incluido un hallazgo cuyo
remedio el informe llamó «barato» y **no lo es**, y una pregunta que no es una mejora sino una incógnita sobre si
P9 cumple: **si un diario importado dispara la señal S2 de la compuerta**.

### 0.15 La otra mitad de D-403, medida antes de encargarla (2026-11-26)

D-403 decidió construir «ahora, como bandera» **dos** salidas, y hasta hoy sólo se ha hecho la de **importar**. La
otra es la bandera de `journal rebuild-from-db` con la declaración **INVERSA**: *la base **SÍ** se restauró*, y por
tanto los borrados posteriores al volcado son incognoscibles.

**La trampa estaba anticipada y la he medido, así que el encargo no tiene que re-derivarla.** Es el **mismo**
problema de §0.13 por otra puerta:

- Una reconstrucción desde un espejo **restaurado** llega **sólo hasta donde llegaba el volcado**, así que acaba
  **por debajo** del punto de control que sobrevivió en el volumen `keyring`.
- Y `rebuild.rebuild_journal_from_rows` (`rebuild.py:112-124`) **rechaza cualquier veredicto que no sea `CORRECT`**
  con `JournalCheckpointMismatch` — `TAIL_TRUNCATED` incluido—, diciendo *«no se escribe nada»*.

**O sea que la bandera inversa, por sí sola, no desatascaría nada**: el motor rechazaría antes de escribir,
exactamente como pasaba con `--accept-journal-loss` antes de arreglarla. Y si se le permitiera escribir sin más, el
arranque se negaría después con el punto de control viejo. **Las dos mitades otra vez.**

**La buena noticia del scoping: la maquinaria ya existe y se reutiliza, no se reescribe.**
`checkpoint.set_aside_superseded_checkpoint` y `checkpoint.restore_superseded_checkpoint` ya están escritas y
probadas, igual que el criterio de **cuándo revertir y cuándo no** (por el estado en que queda el operador, no por
el tipo de excepción) y el de **decidir por el contenido del fichero** ante una interrupción cruda. La forma de la
pieza es la misma: validar → apartar → escribir → resembrar, y revertir si no se escribió.

**Y una diferencia que conviene no aplanar:** aquí **N significa algo mejor** que en la importación. El punto de
control por delante quiere decir que el diario tenía registros que el espejo restaurado **no** tiene, y ésos son
precisamente los borrados que se perdieron con la restauración — o sea, justo lo que la declaración inversa
reconoce. Sigue siendo un **suelo** (el punto de control puede ir legítimamente por detrás del fichero) y sigue
contando registros de **cualquier clase**.

**Lo que NO se puede copiar de la importación**, y es lo que hace que siga siendo una pieza con decisión:

1. **Las dos declaraciones no pueden convivir.** La actual afirma que la base **no** se restauró, y la nueva lo
   contrario. Una invocación con las dos es un error del operador y hay que rechazarla, no elegir una.
2. **Las guardas de señal de restauración tienen que dejar pasar a la nueva, y sólo a ella.** Hoy
   `_restore_marker_blocks_rebuild` y el estado de reconciliación **rechazan** precisamente el caso que la bandera
   nueva viene a cubrir. Ahí está la decisión fina: cuáles de esas señales siguen bloqueando **con** la bandera
   (porque indican algo distinto de «se restauró») y cuáles pasan a ser el **motivo** de usarla.
3. **El mensaje caducado de `_RESTORED_DATABASE_REFUSAL`** que hoy dice que esta segunda salida está **PENDIENTE**
   tendrá que actualizarse **en el mismo encargo**, o se queda caducado al revés — que es el patrón de §107.

### 0.16 Mi arreglo de una frase caducada creó una promesa falsa distinta (2026-11-26)

El re-cierre de la puerta de revisión devolvió **un** bloqueante, y lo causé yo **arreglando** otro. Conviene que
quede escrito así, porque la lección no es sobre el mensaje sino sobre el método.

**Lo que arreglé por la mañana** (§0.14 punto 3): el rechazo de arranque por `TAIL_TRUNCATED` decía *«la orden de
recuperación todavía está pendiente»*, que era falso. Lo reescribí para que nombrara la orden:
`melora journal import-from-backup <dir> --accept-journal-loss`.

**Lo que no comprobé, y es el bloqueante:** ese rechazo salta **siempre** que el punto de control va por delante del
fichero, **incluido cuando el fichero existe y conserva líneas** —un diario truncado por corrupción, o una
restauración **parcial** del volumen de instancia—. Y la importación **empieza** por `require_destination_is_empty`,
que con un diario no vacío rechaza con *«la importación es para un diario perdido y no sobrescribe uno vivo»* y
**salida 2**, cuyo contrato añade «repetir no ayuda».

Así que el operador lee mi mensaje, ejecuta la orden, se come un rechazo y **se queda sin ninguna salida escrita** —
cuando la salida real existe y es barata: **apartar** a mano el diario truncado (no borrarlo: es la prueba de lo que
había) y entonces importar, porque el MAC de la exportación la avala.

**La lección, que es la que me importa de las tres de hoy:** las dos primeras frases caducadas decían «esto no
existe» de algo que existía. La mía dice «usa esto» de algo que **existe pero no aplica en todos los casos en que el
mensaje sale**. O sea que **corregir una frase caducada no es sustituir texto: es comprobar que el remedio nuevo
cubre TODOS los caminos por los que se llega a ese mensaje.** Yo comprobé que la orden existía — no en qué estados
funciona. Es el mismo error que §107 diagnosticó en el comentario vecino **del mismo fichero**, y lo cometí dos
líneas más arriba el mismo día.

**Y una consecuencia práctica para lo que queda:** cada mensaje que nombre una orden debe decir **en qué estado** la
orden sirve, no sólo su nombre. Las órdenes de P9 tienen precondiciones fuertes y asimétricas —una exige el diario
**perdido**, la otra el destino **vacío**—, así que nombrar la orden sin su precondición es media información.

### 0.17 El hallazgo más grave del día: reconstruir con bandera deja vivos los accesos (2026-11-26)

Lo levantó la revisión como hipótesis **sin medir** y lo confirmó la auditoría al pedírselo. **No es un defecto de
mensaje: es de control de acceso**, y por eso bloquea.

**La cadena, verificada por mí señal por señal** (`restore_gate.evaluate_restore_gate_readings`):

- **Si no hay NINGUNA señal, la compuerta ABRE** — medido: `if not signals: return OPEN`.
- **S2 no puede disparar tras reconstruir, y lo garantiza el propio diseño:** `_reconstruct` exige
  `max_journaled_generation == last_generation`, y el contador del espejo nunca va por detrás de él. O sea que
  **reconstruir borra S2 por construcción.**
- **S3 no es el detector de una restauración**, sino de una reconciliación interrumpida: el estado nace `idle` y
  sus únicos escritores son la maquinaria de reclamación. En un volcado propio el valor viene **del volcado**.
- **S1 es el único que puede seguir disparando, y sólo si el marcador SOBREVIVE.** Lo escribe `restore.py:244` y lo
  borra `reconciliation_close.py:82`; la bandera no lo lee ni lo pone.

⇒ **La compuerta queda abierta exactamente cuando el marcador no está y el estado es `idle`.** Y eso se alcanza de
dos formas, las dos naturales: el volumen de instancia se perdió con el marcador dentro —**que es la premisa misma
de necesitar esta orden**— o nunca se escribió porque la restauración no la hizo `melora restore`.

**Por qué la exposición es NUEVA y no heredada:** antes de reconstruir, el arranque **se niega** («falta el diario y
el espejo dice que ya se anexó contenido»). Ese operador estaba **parado**. La orden con bandera es precisamente lo
que lo pone en servicio — con la compuerta abierta.

**Los dos escenarios, y lo que rompe cada uno.** Lo decide **quién hizo el volcado**, por `EXCLUDED_TABLE_DATA`
(verificado por mí en `database_dump.py:90-96,166`: se excluyen los **datos** de `session`, `refresh_token`,
`credential_reset`, `invitation` y `lastfm_link_pending`):

- **Copia de Melora restaurada con `melora restore`:** las cinco tablas vuelven **vacías** y además el marcador está
  puesto ⇒ la compuerta cierra, reconcilia y revoca. **Aquí no hay nada roto.**
- **Copia de Melora pero el marcador NO sobrevive:** no reconcilia, así que **el aviso de la consola es falso** —
  pero las tablas están vacías, así que **no hay residuo**. Defecto de mensaje.
- **Volcado propio y completo** (ADR-0004 §8.4 lo contempla): las cinco tablas vuelven **pobladas**, nadie escribió
  el marcador y el estado viene `idle`. **No se revoca nada.** Sobreviven sesiones y refrescos restaurados por el
  volcado, **incluidos los de las cuentas borradas después de él** — las mismas que esta orden acaba de resucitar
  por diseño.

**Y el atacante no existe: es el ex-usuario.** Quien conserve su refresco, o su cliente con la sesión abierta, no
controla nada del servidor, no interviene en la recuperación, y **vuelve a entrar**. La única barrera hoy es que el
operador haya usado una copia de Melora y no la suya.

**El argumento que me convence de que bloquea, y no es «es grave»:** la orden **tiene el dato y lo tira**. El
operador **declara tecleando** que la base se restauró, y esa declaración acaba sólo en la auditoría — cuando el
sitio donde la compuerta la buscaría está justo al lado.

#### Las dos variantes del remedio, medidas antes de encargarlo

1. **Escribir el marcador `restore-pending`.** `write_restore_marker` **exige un `RestorePlan` completo**
   (`restore_plan.py:100`: directorio de la copia, manifiesto, volcado, medios, carátulas, avatares, diario), y esta
   orden **no tiene ninguno**: haría falta un escritor sin plan o un refactor. Dos cosas suyas que conviene saber:
   **no sobrescribe** un marcador existente, y **lanza** si la presencia es indeterminada.
2. **Poner `restore_reconciliation.state = 'pending'`.** **Medido: `'pending'` YA está permitido** por el `CHECK`
   de la migración `0077` (`("idle", "pending", "running", "failed")`) y `PENDING_RECONCILIATION_STATES` lo honra,
   así que **no hace falta ninguna migración** — importante, con trece pendientes de entrar. Y es un valor que
   **existe en el esquema y nadie escribe todavía**: estaba previsto justo para esto.

~~**Lo que NO está medido y hay que comprobar antes de darlo por bueno:** que la maquinaria de reclamación sepa
arrancar desde `pending`.~~ **MEDIDO Y ELEGIDO el mismo día: sí sabe.** `claim_reconciliation` reclama desde
cualquier estado salvo `running` con lease vivo, y se comprobó con la reconciliación **real**: desde `pending`
completa, deja `idle` y la compuerta abre. Se eligió la **variante 2** y está escrita y probada
(`tests/integration/test_journal_rebuild_closes_gate.py`). **Esta aclaración está aquí porque la puerta siguiente
leyó la decisión como pendiente**, que es el mismo defecto de §107: un documento que dice «falta medir» cuando ya
se midió engaña igual que un mensaje caducado. Y la frase de arriba sobre «un valor que nadie escribe todavía»
también caducó: **ahora lo escribe esta orden**.

### 0.18 El MISMO agujero de accesos existe en la orden hermana (2026-11-26, medido por mí)

La tercera pasada de las puertas lo levantó como asimetría sin motivo escrito, y al medirlo es más que eso.

**El aviso que las dos órdenes comparten** promete que *«al arrancar `api` tras **importar o reconstruir** tras una
restauración, la reconciliación revoca TODAS las sesiones y refrescos»*. Tras §0.17 eso es **cierto para
reconstruir** —deja la restauración pendiente— y **no está garantizado para importar**: `journal_import.py` no
nombra la compuerta en ninguna línea y no deja ningún estado.

**Lo que §106 midió, y el caso que NO cubrió.** Allí se comprobó que un diario importado **por delante** del espejo
dispara **S2** y la reconciliación abre la compuerta sola. Pero eso no es el único resultado posible, y lo he
verificado en el código: `_cross_check_against_mirror` sólo rechaza si `len(lines) < ceiling`, así que **una
exportación cuya cola sea EXACTAMENTE la del espejo se acepta** — y entonces el diario importado queda **igual** al
espejo, **S2 no dispara**, y sin marcador y con el estado en `idle` **no hay ninguna señal**.

⇒ **Compuerta abierta, ninguna reconciliación, ninguna revocación**, y con un volcado propio y completo el residuo
de §0.17 **intacto en la orden de importar**: sobreviven las sesiones y refrescos de las cuentas que la importación
no puede conocer y que por tanto resucitan.

**Bloquea por el mismo criterio que apliqué en §0.17**, y conviene decir por qué me lo creo sin dudar esta vez: ya
acepté una vez el argumento «esa señal dispara sola» basándome en **una** medición, y resultó medir **un** caso de
dos. **La simetría entre hermanas no es estética: es que un agujero cerrado en una y abierto en la otra es un
agujero abierto.**

#### Dos defectos más de la misma familia que van con ello

- **El `UPDATE` no se lee de vuelta, y el éxito afirma que se hizo.** No se mira cuántas filas afectó, y el mensaje
  dice «la restauración ha quedado marcada como pendiente» **siempre**. Si la fila única no está en el volcado del
  operador, afecta **0 filas**, nadie lanza, **el mensaje miente** y `api` muere después con un error opaco. **Es
  literalmente la lección que este mismo commit aplicó al punto de control** —releerlo porque *«que no lanzara no
  prueba que escribiera»*— y aquí no se aplicó. Tercera vez hoy del mismo fondo.
- **El remedio manual que se ofrece primero deja al operador PEOR que la reconciliación.** Dice «revoca a mano
  todas las sesiones y refrescos», y el paso 4 real hace **cuatro** cosas más: pasa a `disabled` las identidades
  resucitadas y revoca **invitaciones pendientes** y **vales de restablecimiento de credenciales**. Quien siga esa
  instrucción al pie de la letra se queda con **cuentas resucitadas habilitadas** y vales del volcado vivos. Una
  instrucción incompleta en un camino de recuperación es peor que ninguna, porque se sigue con confianza.

### 0.19 La decisión de diseño de §0.18, y la primera medición de integración limpia de P9 (2026-11-26)

**Por qué la orden de importar NO lleva `--database-was-restored`.** La hermana la necesita porque reconstruir desde
el espejo es legítimo **sin** restauración: la bandera es lo que distingue los dos casos. En importar no hay dos
casos: su propia ayuda dice *«cuando el diario se perdió **y la base se restauró**»*, o sea que **la base restaurada
es la premisa de la orden, no una declaración del operador**. Así que ahí se deja pendiente **siempre**, y añadir una
bandera sería pedir que se declare lo que la orden ya presupone — una ceremonia que no decide nada enseña al operador
a teclear sin leer, que es justo lo que las ceremonias de esta pieza intentan evitar.

**La simetría que se busca es de EFECTO, no de firma.** Las dos órdenes acaban con la compuerta cerrada; cómo se
llega es distinto porque las premisas son distintas. Lo dejo escrito porque la asimetría de firmas va a parecer un
descuido a la siguiente puerta, igual que la asimetría del orden del `UPDATE` ya pareció una incoherencia hasta que
se escribió su coste en el propio código.

**Primera medición de integración limpia de P9.** `tests/integration` completa, **corrida sola**:
**`3388 passed, 1 skipped` en 7224 s (2:00:24)**, ninguna roja. Dos cosas que conviene retener del cómo:

- Las dos horas **no son el coste normal**: el intento anterior iba por el 34 % tras 48 minutos porque tenía baterías
  de unidad encima, y al matarlo el aviso dijo **«exit code 0»**. La batería de integración **se corre sola**.
- Es la **primera** medición de integración de toda la pieza. Hasta aquí P9 se había medido sólo con unidad y
  arquitectura (**9052 passed, 30 skipped**), que no abren base. Decirlo importa: un verde de unidad no dice nada de
  la compuerta, que es lo que esta pieza cambia.

### 0.20 ESTADO AL CERRAR LA SESIÓN DEL 2026-11-26 — por dónde seguir

**Último commit: `1c6d84b9`.** Árbol limpio. Medido por mí, con línea de resumen leída en los dos casos:
**unidad + arquitectura `9064 passed, 30 skipped`** (208 s) · **integración completa, corrida sola, `3388 passed,
1 skipped`** (2:00:24).

**Lo que queda cerrado y no hay que volver a abrir:** las dos órdenes dejan la restauración pendiente (una por
bandera, la otra por premisa), el `UPDATE` se relee en la misma transacción, `RestoreStateNotLeftPending` está
capturada en las dos con salida 2, el remedio manual incompleto está retirado, y el código muerto
(`JournalRebuiltRestoreStateNotLeft`, su `except`, `_restore_state_not_left_message`) ya no existe.

#### Lo PRIMERO de la próxima sesión: B2, que es un bloqueante de la cuarta puerta

**Un solo campo lleva dos hechos con consecuencias opuestas.** `checkpoint_reseeded=False` significa hoy a la vez:

1. *la resiembra no dejó nada* → punto de control **ausente**, **no** niega el arranque, benigno; y
2. *hay un punto de control presente que NO atestigua la cola* → al arrancar, `classify_checkpoint` ≠ `CORRECT` y
   **el arranque se niega**.

Y todo lo que ve el operador sale por el camino del caso 1: el mensaje dice *«el arranque NO se negará»*, la orden
sale **0** y añade *«arranca ahora los servicios»*, y la auditoría escribe `checkpoint_absent=True` con el fichero
**en disco**. O sea que en el caso 2 el operador arranca confiado, el arranque se niega, el diario ya está escrito y
**la orden no es repetible**.

**Qué está medido y qué no**, y esto importa para no repetir el error de aceptar una afirmación con una sola
medición: la **contradicción interna** está medida —la comprobación distingue dos situaciones y el resultado las
colapsa en la que no niega el arranque—. Lo que **no** está demostrado es un camino de producción que produzca el
caso 2: haría falta un escritor ajeno o un resto en el volumen `keyring`, y la orden exige servicios parados. **Que
no sepamos alcanzarlo no es motivo para dejarlo**: el coste de separarlo es un campo, y el daño aparece en el peor
momento del único camino que existe para desatascar una instancia.

**Remedio:** distinguir los dos hechos en el resultado; el caso 2 sale **3** con un mensaje que diga qué mover a
mano. Y la prueba de hoy (`test_a_reseed_that_neither_writes_nor_raises_is_reported_and_the_journal_is_whole`)
afirma `not checkpoint_file.exists()`: cubre **sólo** el sub-caso benigno.

#### Después de B2, por orden

1. **El mensaje de los rechazos posteriores al `pending` miente por contrato** (N1 de la revisión, y la auditoría lo
   levantó igual como su hallazgo 2). Con la bandera, el `pending` queda puesto antes de escribir, y un
   `JournalRebuildError` posterior sale **2** = «rechazada, **nada tocado**». La compuerta queda cerrada y el
   operador no se entera. Es el lado seguro, pero el contrato miente: hay que pegar al mensaje de 2 y de 1 un «la
   restauración ha quedado marcada como pendiente».
2. **Dos pruebas vacuas, medidas.** `test_a_validation_failure_does_not_leave_the_state_pending` corre con
   `declared=False`, y con la bandera apagada el bloque del `UPDATE` **no se entra nunca**: `events == []` es cierto
   trivialmente y pasaría sin la pre-validación que pretende pinchar. Y
   `test_a_failed_write_after_the_pending_state_is_still_repeatable_with_the_flag` pasaría con el orden anterior
   porque no afirma `events`. Lo que de verdad mide eso es su hermana de integración.
3. **El núcleo síncrono escribe con la bandera y NO cierra la compuerta** (hallazgo 1 de la auditoría).
   `rebuild_journal_from_rows(..., database_was_restored=True)` es público, resucita cuentas y escribe el diario; la
   propiedad de seguridad vive en el envoltorio **de fuera**, no en la función que **escribe**. Hoy hay un único
   llamador de producción, así que no es alcanzable — pero es una garantía colgada del sitio equivocado.
4. **`CHECKPOINT_ABSENT` significa ahora dos cosas y la definición vive en el otro módulo**: `cli.py` lo calcula
   como «lo que queda tras la orden», `audit/entry.py` lo define como el estado **leído**. La fila puede decir
   `checkpoint_absent=True` junto a `checkpoint_state_at_import=usable`, que es contradictorio para quien lea la
   auditoría sin conocer el convenio. El invariante va en `journal_rebuilt`, no en un comentario de `cli.py`.
5. **Lógica duplicada que esta pieza unificó a medias:** «devolver el apartado que apareció tras una interrupción»
   sigue en **dos** implementaciones con forma distinta (`rebuild.py` con retorno temprano, `journal_import.py` en
   línea), y `_restore_checkpoint_or_log` está en los dos módulos. El caso ambiguo (`len(appeared) != 1`) **no deja
   ninguna línea de log**: el `OSError` sí, el ambiguo no.
6. **Integración de este rango**: es un encargo aparte para `test_verifier`, con el código ya puesto. Y recuérdese
   que **el motor de pega no ejecuta el SQL**: la cláusula `AND state='idle'` —la que evita pisar un `running`
   vivo— sólo la puede cubrir la integración.
7. **Re-cierre de las puertas** sobre el diff nuevo, que es la regla de `milestone-gates.md`: lo que se revisó es
   otro árbol.

#### Una hipótesis que NO hay que dar por buena, y lo que falta para resolverla

La auditoría puso en duda una frase que yo había escrito en el docstring: *«que una reconciliación VIVA no corra en
paralelo no lo garantiza ninguna de esas guardas sino `_application_services_block`»*.
`count_application_connections` cuenta **sólo** conexiones con rol de `api`/`worker`, y la reconciliación corre como
`melora_owner`. Si una `api` que reconcilia en su arranque no tiene aún una conexión de rol de app abierta, esa
guarda **no la ve**. **Lo que falta para zanjarlo:** medir si `api` mantiene una conexión de rol de app durante
`run_reconciliation` en su arranque. Hasta medirlo, lo que sí está medido es que **el `AND state='idle'` es lo que
protege el reclamo vivo**, y la frase del docstring debería decir eso y no lo otro.

#### Lo verificado y cerrado por la auditoría, para que nadie lo vuelva a mirar

Privilegio mínimo correcto (el `UPDATE` lo hace `melora_owner`; `melora_app` perdió el `UPDATE` en 0082, el worker
sólo lee en 0084, y **ninguna función `SECURITY DEFINER` escribe esa tabla**). Ninguna fuga de datos en los mensajes,
logs ni `repr()` nuevos. Ninguna ceremonia esquivable. Ninguna guarda nueva que falle abierto. Y la cadena que hace
útil al `pending` está medida de punta a punta: **los cuatro `UPDATE` de revocación corren sin `if`**, así que el
riesgo que me preocupaba —«tras reconstruir no hay tombstones posteriores al volcado, así que no revocaría nada»—
**no existe**.

#### Y lo que sigue siendo del owner, no mío

- **ADR-0044 decisión 8:** endurecer o no la compuerta de arranque. Cambia si su servidor arranca en un caso que hoy
  tolera, así que **la decide él**.
- **La revisión que el código se prometió a sí mismo** sobre tolerar un punto de control ausente o inverificable
  (`CheckpointReading`, mejoras 81 punto 3). Hoy ya hay orden con la que desatascar, así que **el motivo original de
  tolerarlo se ha debilitado** — y eso convierte la revisión en material, no en formalidad.

## 1. Las tres órdenes y la bandera, y qué existe ya de cada una

Fuente: ADR-0004 **§8.6 y §8.7** (`docs/decisions/0004-persistence.md:481-502`). La validación del diario importado
está **ya decidida** en ADR-0044 **decisión 7**.

| orden | qué existe | qué falta |
|---|---|---|
| `restore historical --ignore-tombstones` | **el emparejamiento por digest y el paso a `disabled`**, en `reconcile.contain_resurrected_identities` (`reconcile.py:446`) · la guarda «api y worker parados» (`backup/restore_guard.py`, usada en `cli.py:321-342`) · el patrón de confirmación tecleada (`cli.py:712-756`, `:758-838`) | el subcomando · la **selección** del operador · el productor de `tombstones_overridden` |
| `journal rebuild-from-db` | `reconcile.append_missing_tombstones` (`reconcile.py:178-201`) anexa al fichero lo que el espejo tiene y el fichero no | el subcomando `journal` **no existe** · y el motor **no cubre el caso de P9**: parte de `read_journal_fields` (`reconcile.py:106`), que **falla cerrado si el fichero falta o está vacío** (`:120-125`), que es exactamente el caso |
| `--accept-journal-loss` | nada | todo, y su apunte de auditoría |
| importar una exportación del diario | `format.parse_line` (`format.py:205`) y `format.validate_chain` (`:226`) · el MAC se **produce** y se verifica en el camino de la copia (`export.py:77`, `database_dump.py:267,305`, `manifest.py:47`) | la importación **no existe** · al restaurar **NO se verifica el MAC**, sólo el `sha256` (`restore_plan.py:228-249`) · la **fusión por generación** no existe como función |

**Lo más reutilizable, y conviene insistir en que se adapta y no se reescribe:**
`contain_resurrected_identities` ya hace la mitad de la orden 1 — recorre `app_user`, calcula el digest con **cada
versión de clave presente en los registros** (nunca lee `app_user.subject_digest`, por el relleno), empareja contra
los tombstones, pasa las coincidencias a `disabled`, guarda el seudónimo y revoca sesiones, refrescos, invitaciones y
vales. Falla cerrado si dos registros casan el mismo `user_id` con seudónimos distintos.

**Lo que la orden 1 necesita de distinto:** el mismo emparejamiento **sin el paso de purga** (hoy el paso 5 de la
reconciliación purga), y **filtrado por la selección del operador**.

## 2. El orden del anexado, que es lo que hace que el resto funcione solo

`reconciliation_run.py:180-254` ejecuta ocho pasos, y el **paso 1** es `read_effective_records` (`:197`), que ya
**resta** los digests superados por un `tombstones_overridden` (`reconcile.py:129`).

Así que la orden 1 anexa su registro **antes del paso 1** —que es el «anexa primero» del ADR— y entonces **los pasos
3 a 7 excluyen solos a los resucitados**. Eso explica por qué el consumidor estaba escrito y el productor no: el
diseño ya contaba con esta orden.

**El formato del payload no se elige: está fijado por el lector.** `_overridden_digests` (`reconcile.py:164-176`) une
`fields["subject_digest"]` con `payload["subject_digests"]`, una lista de **hex en minúsculas**, y falla cerrado si
está mal formado. Y `format._check_subject` (`format.py:158`) obliga a sujeto más `digest_key_version`.

## 3. Reparto en piezas

Una pieza por encargo. **Las de integración son encargos aparte**, con el código ya puesto.

| pieza | agente | qué |
|---|---|---|
| **S1** | `server-engineer` | El **productor** de `tombstones_overridden`, con el payload que el lector ya fija, y sus unitarias. Primero porque no depende de nada y lo necesita S2 |
| **S2** | `server-engineer` | La orden **`restore-historical`**: guardas, `instance_id` tecleado, selección de cuentas (o `all` con segunda confirmación), y el anexado antes del paso 1 |
| **S4** | `server-engineer` | **`journal rebuild-from-db`**, incluido el camino que hoy no existe: reconstruir **sin fichero previo**, releyendo `security_journal_entry` y rehaciendo la cadena con `format.build_line` |
| **S5** | `server-engineer` | **Importar** una exportación: `validate_chain`, pertenencia por `instance_id`, **verificación del MAC** con `checkpoint_mac`, cruce con el espejo y **fusión por generación** con fallo cerrado |
| **S6** | `server-engineer` | **`--accept-journal-loss`** y su apunte de auditoría |
| **S7** | `server-engineer` | Que los mensajes de **S4 y S5** nombren la salida. Hoy no la nombran: `startup.py:160-163` dice sólo «Restaure el fichero del volumen de instancia» y `restore_gate.py:173-192` sólo «no sirve hasta que la compuerta esté abierta» |
| **T1..Tn** | `test-verifier` | Integración, por caminos |
| **S8** | — | **La revisión obligada de la compuerta** (ADR-0044 decisión 8). Va **al final** y **es decisión del owner**, porque cambia si su servidor arranca en un caso que hoy tolera |

## 4. Trampas medidas, para que vayan en los encargos

1. **Ninguna prueba del repositorio parchea `builtins.input`** (grep en `tests/unit/`). P9 necesita `input()` para
   teclear el `instance_id` y para la segunda confirmación de `all`, así que **establece ese patrón**; no hay
   precedente que copiar.
2. **La plantilla de pruebas de consola es `tests/unit/test_restore_command.py`** (5 pruebas, `:66-130`), pero sólo
   ejercita el estilo `--yes`, no el tecleado.
3. **Reescribir los mensajes de S4/S5 puede romper pruebas que fijen las cadenas literales** —candidatas
   `tests/unit/test_security_journal_startup.py` y `tests/unit/test_restore_gate.py`—. Comprobarlo antes, y si fijan
   el literal **actualizar la prueba, no relajarla**.
4. **`restore_tombstones` exige `restore_reconciliation.state = 'running'`** (`reconcile.py:349-360`, función
   `SECURITY DEFINER` de la 0078). La orden 1 tiene que satisfacer esa guarda, no rodearla.
5. **La cadena del diario es SHA-256 sin clave** (`format.py:144-157`), así que **una línea forjada pasa
   `parse_line`**. Por eso la importación necesita el MAC: es lo único que no puede falsificar quien no tenga el
   llavero.
6. **CORREGIDA (2026-11-26). El checkpoint NO vive en el volumen de instancia: vive en el `keyring`**
   (`config.security_journal_checkpoint_directory`, `config.py:1417`, D-90), que es justamente el volumen que el
   operador respalda aparte. **Lo que escribí aquí decía lo contrario y cambia el alcance entero de P9**, porque de
   ahí sale que el checkpoint **sobrevive** a la pérdida del diario y por tanto va **por delante** de una exportación
   antigua: ver §0.11 y §0.13. `_set_aside_unverifiable` (`checkpoint.py:190`) sigue siendo el precedente de «aparta
   el checkpoint que no se puede verificar», y **sólo** como mecanismo: se traga el `OSError` y sigue, que es lo
   contrario de lo que hace falta cuando el apartado es condición para escribir.
7. **Una orden que debe correr sobre una instancia rota se despacha ANTES de `load_settings()`**. Precedente:
   `lastfm dismiss-purge-notice` (`cli.py:165-169`), con el comentario que lo justifica. Vale para
   `rebuild-from-db` y `--accept-journal-loss`, que corren con la compuerta cerrada.
8. **Los códigos de salida están convenidos** (`cli.py:367-370`): 0 hecho · 1 fallo antes de tocar la base
   (repetible) · 2 rechazada sin tocar nada · 3 la base ya se tocó y queda algo a mano.
9. **S4 y S5 no corren en el worker** (`restore_gate.py:149-153`): el worker no tiene `k_tombstone`.

## 5. Lo que P9 NO hace, dicho para que no crezca

- **No** añade API ni interfaz. §8.6 es explícito: la autoridad sobre una restauración es de quien controla el
  anfitrión, el `.env` y el llavero, y con la compuerta cerrada la API no sirve.
- **No borra tombstones**, ni del diario ni de `user_tombstone`: quedan **superados** sólo para esos digests y sólo
  hasta esa generación.
- **No reactiva** las cuentas resucitadas: vuelven **desactivadas** y sin sesiones, y el owner decide (**D-93**).
- **No finge** que una exportación sea la más reciente. El MAC prueba que es auténtica y completa **hasta esa copia**;
  lo posterior sigue siendo incognoscible, y es exactamente lo que `--accept-journal-loss` obliga a reconocer
  (ADR-0044 decisión 7, punto 6).

## 6. La batería completa encontró lo que las medidas parciales no podían (2026-11-30)

### 6.1 Tres rojas mías, y una verde que mentía

La primera batería de integración sobre el árbol de P9 dio **`3 failed, 3393 passed, 1 skipped` en 7209 s (2:00:09)**.
Las tres rojas eran del fichero nuevo `tests/integration/test_journal_restore_pending_paths.py`, y **ninguna de
producción**: el recuento cuadra (3388 de la medición anterior + mis 8 nuevas = 3393 + 3).

**La causa, medida:** en la base de pruebas compartida el espejo del diario **no puede ser contiguo**. **47** pruebas
de integración hacen `TRUNCATE security_journal_entry` y ninguna baja el contador, así que al llegar este fichero hay
filas sólo en la cola (medido: 127 y 128 con el contador en 128), y `_cross_check_against_mirror` exige las filas
anexadas seguidas `1..H_b`. Reponer las de abajo **no es cuestión de convención**: el gatillo de la migración 0075
rechaza insertar una generación pasada (`ME_INSERT`) y rechaza bajar el contador (`ME_LOWER`). El único estado limpio
es el espejo **vacío** con el contador donde esté, que es lo que hacen esas 47.

**No es un defecto de producción**, y se comprobó antes de tratarlo como artefacto: en `src` no hay ningún `DELETE` ni
`TRUNCATE` del espejo — `startup.py` ya lo documentaba—, así que la no-contiguidad la produce la base compartida y no
un rechazo indebido de la orden de importar.

**Y el hallazgo que más valía no fue ninguna de las rojas, sino la verde de al lado.** La prueba del rechazo por MAC
forjado llevaba un `pytest.raises` **sin `match`**, y se estaba rechazando por la no-contiguidad **sin llegar a mirar
el MAC**: habría seguido verde aunque la comprobación del MAC desapareciera del código. Ahora lleva `match` ella y la
negativa del arranque. La lección general está en `.claude/rules/testing.md`, porque no es de esta pieza.

**Método que conviene repetir:** el rojo se reconstruyó en **25 segundos** con tres ficheros en el orden que lo
provoca (`pytest <truncador> <que anexa> <el mío>`, que respeta el orden de la línea de órdenes) en vez de esperar dos
horas. Arreglo, verde con el mismo orden (21), el fichero dos veces seguidas (16) y junto a sus vecinos (15).
Commit `59813b35`.

### 6.2 Puertas sobre `0d858ce1..HEAD`: revisión PASS y auditoría PASS

Las dos read-only, en paralelo y sin tocar el clúster. Lo que **yo** verifiqué de sus informes en vez de creerlo:

- **La función unificada no está en el camino que decide el arranque.** `startup.py` llama a `classify_checkpoint`
  **directamente**; `checkpoint_contradicts_journal` sólo la usan `rebuild.py` y `journal_import.py` para calcular
  `checkpoint_left_contradicting`, que alimenta informe, auditoría y código de salida. Una equivocación ahí no puede
  abrir el arranque.
- **El matiz que el revisor dejó dicho como no medido, medido: la importación NO marca `journaled_at`** (sólo lee las
  filas que ya lo tienen). Así que su hallazgo H2 **es real**.

### 6.3 Cola de hallazgos no bloqueantes, con su disposición

Ninguno bloquea, y **ninguno se toca mientras la batería corre**: editar un fichero que pytest aún no ha importado
dejaría la medición describiendo un árbol a medio modificar.

| # | qué | disposición |
|---|---|---|
| H2 | el docstring del fixture afirma que se mide «el arranque real», y con el espejo vacío la ventana `journaled_at` del arranque devuelve **cero filas**, así que la prueba del punto de control ausente sólo mide la política del punto de control | **arreglar**: decirlo en el docstring. La prueba no es vacua —mide lo que su nombre dice—, pero el docstring promete más |
| H4 | el docstring del fixture nombra `melora_ci` mientras el del módulo dice que ningún nombre de base va escrito ahí | **arreglar**: «la base de pruebas compartida» |
| H5 | la prueba unitaria nueva no cubre `LINE_MISSING` ni el caso «por detrás» de la lambda de índices de `journal_import.py` | **arreglar**: dos casos más, sin tocar producción |
| H1 | `startup.py` mantiene su propia puerta «sólo USABLE» y no llama al helper, cuyo docstring dice que devuelve «lo que el arranque negaría» | **atar con una prueba**, no refactorizar el arranque: es la superficie más sensible y el refactor cambiaría comportamiento por comodidad de lectura. (Se cerró con una prueba **unitaria parametrizada**, no de arquitectura: ejecuta los dos lados **con la misma búsqueda de shas**, que ata más que leer el código con `ast`. «De verdad» sería inexacto: la búsqueda del arranque va parcheada, y es justo el límite que explica el párrafo siguiente) |
| H3 | `test_a_rejected_import_leaves_the_gate_open` no evalúa la compuerta, sólo el estado | **arreglar el nombre o la aserción**; preexistente, el fixture no lo empeora |
| 3b | el fixture deja una fila pendiente permanente y el contador +1 por prueba | **lo resuelve la propia batería**: este fichero corre a mitad, así que dos tercios de las 3400 corren después con esas pendientes encima. Si la batería sale verde, la hipótesis queda refutada por medición |

### 6.4 Integración limpia, y los seis hallazgos cerrados (2026-11-30)

**`3396 passed, 1 skipped` en 6891.95 s (1:54:51)**, corrida **sola**, con línea de resumen leída y comprobado que no
hay `KeyboardInterrupt`, `INTERNALERROR` ni `stopping after` por encima. El recuento cuadra exacto: 3388 + las 8
nuevas = 3396. Es la **primera medición de integración limpia** sobre el árbol de P9, y con ella **3b queda refutada
por medición**: dos tercios de la batería corrieron después del fichero, con sus filas pendientes encima.

Cerrados después: **H2** y **H4** (el docstring del fixture dice ahora entero lo que el espejo vacío deja de medir,
la ventana `journaled_at` del arranque incluida), **H3** (la prueba del rechazo **evalúa** la compuerta, que es lo que
su nombre promete; el estado en `idle` era la causa, no el efecto) y **H5** + **H1** en la unidad: una prueba
parametrizada ata el helper al arranque —devuelve `True` **si y sólo si** `verify_checkpoint_against_tail` se niega—
sobre los ocho casos, más `LINE_MISSING` y el caso «por detrás» del índice. `tests/unit/test_security_journal_checkpoint.py`
pasa de 24 a **34**, medido por mí. H1 se cierra **atando**, no refactorizando el arranque.

**El alcance exacto de ese «si y sólo si», porque la frase de arriba es más amplia de lo medido** (lo señaló la
revisión del re-cierre, y tiene razón): la prueba da a los **dos** lados el **mismo** diccionario de shas, así que ata
**la puerta y el veredicto**, que es la decisión. **No** ata las tres búsquedas del sha, que son distintas en cada
llamador: el lector de fichero de `startup`, la lambda `lines[generation - 1]` de `journal_import.py` y el diccionario
de `rebuild.py`. La lambda «por detrás» sí la recorre una prueba que ya existía
(`test_a_usable_checkpoint_legitimately_behind_with_the_right_sha_is_benign`, **la de
`tests/unit/test_security_journal_import.py`**: ese nombre existe en **dos** ficheros y la lambda que interesa es la
de importación). O sea: el «si y sólo si» vale para la
**decisión**, no para las búsquedas, y así hay que citarlo.

**Y «la decisión» es el booleano «se niega», no el veredicto** (lo precisó la auditoría de la pasada final, y es la
clase de matiz que luego se cita mal). Medido en uno de los ocho casos del borde: con una cola sin `instance_id` y una
lectura USABLE en la generación 0, **los dos niegan pero con veredictos distintos** — el arranque da `TAIL_REPLACED`
porque compara contra `tail.last_sha256= ""`, y el helper da `LINE_MISSING` porque su lector devuelve `None`. La
prueba afirma la equivalencia del **booleano**, que es lo que dice afirmar. Nadie debe citarla como «dan el mismo
veredicto».

### 6.5 Un rojo intermitente, medido una vez y NO reproducido — queda abierto

**Lo medido.** En **una** ejecución, `test_a_contradicting_checkpoint_left_by_the_import_makes_the_real_startup_refuse`
falló con `checkpoint_left_contradicting` en `False` cuando tiene que ser `True`. La línea de registro, literal:

```
ERROR melora.platform.security_journal.checkpoint:checkpoint.py:265 security_journal.checkpoint_superseded_set_aside attested_generation=46 preserved_as=journal.checkpoint.superseded-g46-20261130T130833154322Z-fe7f
ERROR melora.platform.security_journal.journal_import:journal_import.py:432 security_journal.checkpoint_reseed_not_attesting_tail state=usable last_generation=44 contradicts_journal=False
```

O sea que la relectura del punto de control resembrado lo vio **USABLE en la 44 y con veredicto `CORRECT`**, cuando la
resiembra de la prueba lo escribe con un sha de `"f"*64` que **no** puede cuadrar con la línea 44.

**Lo NO reproducido.** Después: el fichero entero **10 veces seguidas** verde (8/8 cada vez), la prueba aislada verde,
y el trío ordenado **21 passed**. En total ~90 ejecuciones posteriores de esa prueba sin un solo rojo.

**Lo que es inferencia y se dice como tal.** El único rojo cayó mientras un subagente corría su propia batería, o sea
**bajo carga de CPU**, que es la misma forma de la roja inestable conocida de `test_artwork_fetch_step2`. Pero no he
encontrado en el código un camino que convierta `"f"*64` en el sha correcto, así que **la causa no está explicada** y
no la doy por entendida.

**Qué hacer con ella.** No bloquea: la prueba hermana y las unitarias nuevas cubren la misma decisión, y el arranque
real sigue negándose. Pero queda **abierta** y con su línea de registro escrita aquí para que el próximo rojo igual se
reconozca en vez de diagnosticarse de cero. Si reaparece, lo primero que hay que mirar es la **relectura** del fichero
del punto de control tras la resiembra, no la función que clasifica.

**Una hipótesis descartada y la firma afilada (2026-11-30, tras la auditoría).** La auditoría propuso que el
`monkeypatch` de `write_checkpoint` no estuviera en efecto y hubiera corrido la resiembra **real**. **Queda refutada
leyendo el código:** ese registro se emite **sólo dentro** de la rama en que la relectura **no** cuadra con la cola
(`journal_import.py`: la condición está en la 424 y el registro en la 432). Con la resiembra real, la relectura habría cuadrado exactamente, la
condición habría sido falsa y **no habría aparecido ninguna línea**. Apareció, así que el parche estaba puesto.

Y de ahí sale una firma **mucho más estrecha** que la de la primera anotación: con `state=usable` y
`contradicts_journal=False`, el veredicto tuvo que ser `CORRECT`, y un `CORRECT` con la cola en 44 significa un punto
de control **por detrás de la 44 y con el sha correcto de su propia generación** — no el `"f"*64` que la prueba
escribe, y no el que se apartó (que iba por delante, en la 46). O sea que lo que hay que explicar no es «por qué
clasificó mal» sino **de dónde salió un punto de control legítimo y antiguo en un fichero que la prueba acababa de
dejar ausente**. El siguiente paso natural, cuando reaparezca, es registrar **quién** escribió ese fichero.

No se persigue más ahora, y se dice por qué: 1 rojo en ~90 ejecuciones, con la decisión cubierta por otras pruebas y
con el arranque negándose igual. Perseguirlo ahora sale más caro que registrarlo bien.

### 6.6 El lector del diario es más permisivo que el escritor (2026-11-30, **HECHO** en `d42dc61d`)

> **Estado al cerrar.** Arreglado en `parse_line`, **al final** de la función para no cambiar el texto de ningún
> rechazo anterior. Y apareció **la otra mitad de la misma asimetría**, que esta sección no preveía: el sha se calcula
> sobre el contenido tal cual, así que los **tipos** de los campos no están atados por el hash y una generación podía
> llegar como `"7"`, `1.0`, `None` o `[1]`; `bool` es subclase de `int`, así que `true` se colaba **como generación 1**.
> Sin rechazo eso no salía como negativa del diario sino como `TypeError` crudo (`reconcile.py` compara con `<`) o
> `ValueError` (`writer.py` hace `int(...)`). Van las dos en el mismo commit.
>
> **No hubo que tocar el escritor**, y eso era un hecho que yo había afirmado leyendo el código y que **nadie había
> medido** —lo señaló el propio agente en su informe, honestamente, y tenía razón—. Ahora está medido: una prueba
> nueva del escritor planta la línea de generación 0 y exige `JournalCorrupt` con el motivo fijado.
>
> **Y esa prueba, vista en rojo, demuestra en vivo la regla que escribí esta misma mañana:** sin la guarda `flush`
> **sigue** lanzando `JournalCorrupt`, pero por otro motivo («el diario va por detrás de lo que el espejo dio por
> anexado»). Un `pytest.raises` pelado habría seguido **verde**. Es la mejor prueba de que el `match` no es adorno.
>
> El forjado de la línea vive en **un solo cuerpo** (`tests/support/forged_journal_line.py`) porque lo necesitan las
> pruebas del lector y las del escritor: si deja de ser fiel, las dos se vuelven **vacuas a la vez** y ninguna avisa.
> Novena aparición de «dos sitios decidiendo lo mismo», cerrada al nacer.
>
> Medido: `tests/unit tests/architecture` → **9141 passed, 30 skipped** (231 s), línea de resumen leída. Cuadra con
> las 9130 anteriores más las 11 nuevas. Los dos comentarios menores del final de esta sección también están puestos.
> Queda pendiente la integración, que es la medición que cuenta, y las dos puertas sobre este diff.

Lo que sigue es la redacción original, que se conserva porque explica **por qué** importaba:

Lo encontró la puerta de revisión sobre la guarda nueva de `write_checkpoint`, y lo dejó dicho como **inferido
leyendo el código, no medido**. Hay que medirlo antes de arreglarlo, pero la asimetría está a la vista:

- **`build_line` rechaza `generation < 1`** al escribir (`format.py`, sobre la línea 186).
- **`parse_line` NO lo comprueba** al leer (`format.py`, sobre la 205-223): valida campos, versión, el sha propio y
  la forma canónica, pero no el rango de la generación.

**Por qué importa, y no es cosmético.** Quien tenga acceso al fichero puede dejar como última línea una
**autocoherente con `generation` 0 o negativa** y el `instance_id` correcto. Entonces `_read_tail` la devuelve con
`instance_id` puesto, `attest_under_lock` no hace el `return` que sólo cubre la cola vacía, y **antes de la guarda el
siguiente vaciado le firmaba un punto de control**: la historia truncada quedaba **avalada por una firma válida**.
Las líneas van encadenadas por hash pero **no llevan MAC**; el MAC es del punto de control. Así que firmar es
precisamente lo que convertía un fichero manipulado en uno creíble.

**El alcance exacto, porque la primera redacción de este párrafo era más amplia de lo medido** (lo acotó la
auditoría, y la corrección es mía): ese camino **exigía además que el espejo no tuviera ninguna fila anexada**. Con
historia en el espejo, `_window_is_attested` ya lo frenaba antes de la guarda. O sea que era un agujero de un estado
concreto —instancia recién nacida, o espejo vacío—, no de cualquier instancia. La **asimetría** lector/escritor es
real igual; lo que no era real es el alcance que le puse.

~~**Y un efecto que la auditoría vio y la revisión no:** `flush_and_checkpoint` se llama **también desde las
peticiones** (`app.py`, sobre la 1101), así que en ese estado no fallaría sólo el arranque: **fallaría una
petición**. Eso sube la prioridad del arreglo del lector.~~

**FALSO, y el error es mío de método (corregido el 2026-11-30 por la auditoría del arreglo).** Lo medí yo después:
los **seis** sitios de petición que llaman `flush_and_checkpoint` —`password_change.py`, `user_access_change.py`,
`user_account_deletion.py`, `owner_transfer.py`, `credential_reset_redeem.py` y `owner_break_glass.py`— envuelven en
`except Exception` y registran **sólo `type(exc).__name__`**. Por esa vía **nunca hubo un 500**, ni con el error
crudo.

Lo que falló no fue la lectura ajena, fue la mía: tomé la afirmación de un informe, comprobé que el llamador
**existía** y **no** comprobé qué hace con la excepción. Es el mismo descuido que llevo toda la sesión cerrando en
otros, cometido por mí; y es la cuarta vez hoy que una afirmación mía resulta más amplia que lo medido.

**Dónde sí importa, que es el motivo verdadero:** el **arranque**. `initialize_and_flush_journal` captura **sólo**
`JournalCorrupt`, así que cualquier otro tipo cae en el `except Exception` genérico con `logger.exception` y el
operador ve una traza en vez de la negativa. La prueba nueva mide algo valioso; lo que estaba mal era su
justificación.

**Lo que la guarda nueva ya arregla:** ese camino ya no firma, lanza. O sea que la guarda vale más de lo que yo creía
al pedirla — no es higiene, cierra eso.

**Lo que queda mal, y es mío:** el `ValueError` **atraviesa** `reader.run_in_use` (`startup.py` sólo captura `OSError`
ahí) y el arranque sólo convierte `JournalCorrupt`, así que el operador vería una **traza** en vez de una negativa
limpia — y eso **contradice el docstring de `flush_and_checkpoint`**, que promete que nunca lanza por el punto de
control. Un cierre en seguro, pero deshonesto en la forma.

**Arreglo decidido, pendiente de ejecutar:** que el **lector** rechace `generation < 1` como `JournalCorrupt`, que es
donde está la asimetría y lo que el escritor ya exige. Con eso la negativa vuelve a ser limpia, el docstring vuelve a
ser verdad, y la guarda del punto de control queda como lo que debe ser: una red que nadie debería alcanzar.

**Por qué no se ha hecho ya:** la batería de integración completa está corriendo sobre este árbol, y tocar un fichero
que pytest aún no ha importado dejaría la medición describiendo un árbol a medio modificar. Se hace después, se mide,
y vuelve a pasar por las dos puertas porque toca producción.

**Pendientes menores de la misma puerta** (los dos en ficheros que pytest importa, así que esperan igual): un
comentario que este mismo commit dejó obsoleto —pregunta «si `write_checkpoint` lo puede firmar», que el commit
responde— y con un «ver informe» que no existe en el repositorio; y el comentario de la guarda, que dice «con la cola
vacía compara contra GENESIS_PREV» cuando eso vale **sólo** con la cola del fichero vacío **y** el sha `GENESIS_PREV`
(con otro sha los dos lados niegan y coinciden).

### 6.7 La cuarta integración sobre el árbol de la guarda: una roja ajena, y lo que medí de ella (2026-11-30)

**La medición, con su línea de resumen leída** (corrida **sola**, sin nada más contra el clúster):

```
1 failed, 3395 passed, 1 skipped, 3 warnings in 7484.73s (2:04:44)
FAILED tests/integration/test_scrobble_purge.py::test_batches_of_500_take_two_passes_and_the_purge_is_idempotent
```

La sesión **llegó al final**: hay resumen, y por encima no hay `KeyboardInterrupt`, ni `stopping after N failures`,
ni `INTERNALERROR`. Así que el número describe algo, al contrario que la de la sexta mentira del `exit code 0`.

**Por tanto `80db89f2` NO se puede reportar como integración verde.** Es `1 failed / 3395 passed`, y lo digo así.

**No es mía, y lo demuestro en vez de afirmarlo** (es la tercera vez hoy que me corrijo por afirmar de más, así que
aquí va la prueba y no la convicción): el último commit que toca `scrobble_outbox_store.py` es del **2026-10-30**, el
del módulo del purgado del **2026-10-30**, y el de la prueba del **2026-11-06**. Ningún commit de esta sesión los roza.

**No reproducible:** el fichero entero, **6/6 verde en 3,18 s** aislado.

**Lo que la roja dice, y por qué no es un fallo de aserción cualquiera.** El SQL lleva `LIMIT :batch_size` con 500 y
borró **700**, o sea *todas* las sembradas. Un `LIMIT` no se salta por azar, así que fui a buscar el mecanismo:

1. **Hipótesis del reescaneo, REFUTADA por medición.** Si el `IN (subconsulta)` se planificara como bucle anidado que
   **reejecuta** la subconsulta por fila externa, cada pasada traería sus propias 500 y saldrían las 700. Lo medí
   sembrando las 700 filas igual que la prueba y forzando **cinco** planes distintos
   (`enable_hashjoin`/`enable_mergejoin`/`enable_material`/`enable_hashagg`/`enable_sort` en apagado, y con y sin
   `ANALYZE`), todo en transacciones que acaban en `ROLLBACK` sobre `melora_ci`. **Las cinco borran 500**, y en las
   cinco el nodo `Limit`/`LockRows` ejecuta `loops=1`. La hipótesis está muerta.
2. **Mecanismo que SÍ reproduce el número exacto:** un `batch_size` **nulo**. En PostgreSQL `LIMIT NULL` significa
   *sin límite*. Medido en la misma sonda: `batch_size=500` → **500 borradas**; `batch_size=None` → **700 borradas**.
   Es el único camino que encontré capaz de producir un número por encima del tope, y da clavado el que se vio.

**Lo que es medido y lo que no, separado a propósito.** Medido: que un límite nulo deja el borrado sin tope y produce
700. **No medido, y por tanto no afirmado:** que en esa ejecución el valor llegara nulo — `PURGE_BATCH_SIZE` es un
literal `500` y no he encontrado ningún camino de código que pase `None`. O sea que tengo el **mecanismo** y **no**
tengo el **disparador**, y así queda escrito para que el próximo rojo igual no se diagnostique de cero.

**Qué hago con ella, y qué no.** No es de M25 ni de P9: va a `docs/improvements.md` §110 con la evidencia y el
endurecimiento que propongo (que el store se niegue a un tope no positivo o nulo, en vez de convertirlo en «borra
todo»). **No lo arreglo ahora por mi cuenta:** toca código de Last.fm, ensancharía el diff del re-cierre fuera de su
alcance, y eso lo decide el owner. Lo digo en voz alta en vez de colarlo.

**Consecuencia de secuencia, que es lo que de verdad importa:** como §6.6 toca producción, **la batería que cuenta es
la de después de §6.6**, no ésta. Si esa vuelve con la misma roja, ya está escrito aquí por dónde empezar; y si vuelve
verde, queda como intermitente ajena con su mecanismo identificado.

### 6.8 La quinta integración, verde — y una aritmética mía que se la dio por el motivo equivocado (2026-11-30)

Sobre el árbol final (`33860acd`), corrida **sola**, con línea de resumen leída:

```
3396 passed, 1 skipped, 3 warnings in 7247.20s (2:00:47)
```

Sesión completa: hay resumen y por encima no hay `KeyboardInterrupt`, `stopping after N failures` ni `INTERNALERROR`.
Así que **se cumple el caso que §6.7 dejó escrito**: la roja de `test_scrobble_purge` **no se reprodujo**, y queda como
intermitente ajena con su mecanismo identificado y su disparador **todavía sin encontrar** (§110 de `improvements`).

**Y aquí va una corrección mía, porque llegué a la conclusión correcta razonando mal.** Al leer el resumen dije que el
recuento «cuadra hacia arriba con 3395 + 1 prueba nueva». **Es falso, y la aritmética lo demuestra:**

| medición | recogidas |
|---|---|
| §6.7 | `1 failed + 3395 passed + 1 skipped` = **3397** |
| §6.8 | `3396 passed + 1 skipped` = **3397** |

**La recogida es idéntica.** No hay ninguna prueba nueva: lo que cambió es que la que fallaba ahora pasa. El `+1` de
`passed` es exactamente la roja de §6.7 convertida en verde.

**Por qué importa la distinción y no es pedantería.** Si de verdad hubiera una prueba nueva, el número **mayor** sería
una explicación inocente del cambio y la roja de §6.7 seguiría sin respuesta. Siendo la misma recogida, el verde dice
algo concreto y comprobable: **esa prueba, esta vez, pasó**. Mi versión tapaba el único dato nuevo que la medición
traía.

**Lo que esto añade a la regla de `testing.md`**, que hasta hoy decía comprobar que el recuento no sea **menor** de lo
esperado (señal de sesión cortada): un recuento **mayor** también hay que explicarlo, y la explicación correcta se
obtiene comparando **recogidas** (`passed + failed + skipped`), no `passed` contra `passed`. Comparar sólo los verdes
hace que una roja que se arregla parezca una prueba que se añade.
