# Agent boundaries

- El orquestador mantiene el estado; los especialistas devuelven resultados estructurados.
- Handoffs acíclicos por defecto. Evitar cadenas de subagentes profundas.
- Un agente no debe redescubrir información ya convertida en un artefacto canónico verificable.
- `downtify/` es read-only.
- Los agentes de código trabajan **solo en su subtree asignado**.
- El aislamiento en worktree es **obligatorio cuando se lanzan varios agentes de código en paralelo**, y opcional cuando se ejecutan en secuencia.
  ~~Nota (2026-09-16, M0): en esta máquina la creación de worktrees está rota — Git escribe dentro del worktree un `gitdir:` con ruta POSIX inexistente en Windows.~~
  **CADUCADA (2026-11-22). Medido: los worktrees funcionan.** Con Git **2.54.0.windows.1**, `git worktree add` crea el árbol y escribe un `gitdir:` con ruta **Windows válida**; dentro funcionan `status`, `log` y `checkout`. Comprobado creando uno, escribiendo en él, revirtiendo y retirándolo.

## Paralelismo de agentes de código: lo que de verdad lo limita (2026-11-22)

El owner pidió explícitamente lanzar en paralelo *«siempre que puedas lanzar agentes que trabajen en paralelo sin
romper el flujo de trabajo […], los que no se puede pues ejecútalos uno a uno»*. Con los worktrees arreglados, el
cuello **no es git**: son dos cosas, y las dos tienen solución.

1. **Colisión de ficheros.** Se evita **repartiendo ficheros, no temas**, y diciéndolo en el encargo con una lista
   explícita de «tus ficheros» y otra de «no toques». Y hay que añadir la frase que evita el ruido: *si `git status`
   te muestra cambios que no son tuyos, son de otro agente — no los toques, no los comites y no los reportes como
   defecto*. Sin esa frase, un agente honesto gasta turnos avisando de trabajo ajeno.

2. **La base de pruebas compartida, que es la trampa de verdad.** Las pruebas de integración hacen `TRUNCATE`
   globales sobre `MELORA_TEST_DB_NAME`, así que **dos agentes contra la misma base se pisan y producen rojas
   falsas** — y depurar una roja falsa cuesta más que el paralelismo que ganas.

   **Resuelto:** existen **cinco** bases de pruebas en el clúster, las cinco propiedad de `melora_owner` y
   migradas a la cabeza: `melora_ci`, `melora_b_ci`, `melora_c_ci`, `melora_d_ci` y `melora_e_ci`. Se asigna **una
   por agente** en el encargo:

   ```
   MELORA_TEST_DB_NAME=melora_b_ci ./.venv/Scripts/python.exe -m pytest <rutas> -q
   ```

   Funciona porque `load_dotenv_into_environ` usa `os.environ.setdefault`, así que **la variable exportada gana
   sobre `.env`** y no hay que tocar el `.env` del owner. El sufijo importa: `conftest.py` **exige** que el nombre
   acabe en `_ci` o `_test`, así que `melora_ci2` sería **rechazado** y `melora_b_ci` vale.

   Al lanzar **pytest** se pone sólo `MELORA_TEST_DB_NAME`; `MELORA_DB_NAME` explícito es para los comandos que
   abren la base **fuera** de pytest (alembic a mano), y ahí sigue siendo obligatorio.

   **Las cinco bases aíslan los DATOS, no los nombres escritos a mano.** Hay pruebas que llevan `melora_ci`
   **literal** y por tanto **sólo pasan en esa base**; en cualquier otra dan una roja que parece una regresión y no
   lo es. Medidas hasta ahora, **tres** — y el número **crece cada vez que alguien escribe una prueba nueva que
   nombra una base**, así que convine contarlas en vez de decir «un par»:

   - `tests/integration/seed_merged_artist.py:45` — **lanza** si la base no es `melora_ci`, así que
     `test_admin_catalog_merges_artists.py` (5 pruebas) sólo corre ahí.
   - `tests/integration/test_reconciliation_wiring.py` — compara contra `[("melora_ci", "melora_owner")]`, así que
     falla con cualquier otro nombre (medido el 2026-11-23: rojo en `melora_b_ci`, verde en `melora_ci`).
   - `tests/integration/test_backup_pass_lock_reader.py` (añadida el **2026-11-24**) — necesita **dos** bases: la
     asignada y **otra** del clúster, para demostrar que el lector de la clave 15 filtra por base. Lleva
     **`melora_e_ci` literal** como «la otra», así que **falla si la base asignada ES `melora_e_ci`** (el cerrojo se
     tomaría y se leería en la misma). No es un defecto del lector: es el reparto.

   **Lo que esta tercera enseña y las dos primeras no:** una prueba puede necesitar **dos** bases a la vez, así que
   repartir «una base por agente» no basta — hay que mirar si la prueba abre una segunda. Y de las cinco bases,
   **`melora_e_ci` ya no es libre para asignar** mientras esa prueba exista.

   **Y una cuarta clase de trampa, distinta de las tres anteriores (2026-11-25): una prueba que muta un `GRANT`.**
   `tests/integration/test_lastfm_dismiss_notice_audit_row.py` hace
   `REVOKE INSERT ON audit_event FROM melora_app` sobre **la base asignada**, ejecuta el comando para demostrar que
   entonces la fila **no** se escribe, y lo devuelve en un `finally` que además **comprueba** que quedó puesto. Es
   una contraprueba legítima y es lo único que demuestra que su prueba hermana **no es vacua**.

   Lo que hay que saber al repartir, que es el alcance exacto: **una** prueba, medida, y sólo sobre su base asignada
   —nunca la del owner—. Pero mientras esa ventana está abierta, **cualquier otra prueba que inserte en
   `audit_event` en esa misma base falla**, y una interrupción dura entre el `REVOKE` y el `GRANT` deja la base sin
   el permiso hasta que alguien lo reaplique. Así que **no se asigna esa base a dos agentes a la vez**, y ante una
   roja de auditoría inexplicable en una base alternativa, lo primero que hay que comprobar es si el permiso está
   puesto, no el código.

   **Y una QUINTA clase, medida el 2026-11-30: una prueba que BORRA una fila única compartida.**
   `tests/integration/test_journal_restore_pending_paths.py::test_leave_restore_pending_raises_when_the_single_row_is_missing`
   hace `DELETE FROM restore_reconciliation WHERE id = 1` sobre **la base asignada** —es la única forma de demostrar
   que el `UPDATE` que afecta a **0 filas** ya no pasa inadvertido— y la repone en un `finally` con
   `ON CONFLICT (id) DO NOTHING`.

   Es una contraprueba legítima y es lo único que cubre ese caso. Lo que hay que saber al repartir:

   - **Mientras esa ventana está abierta, cualquier otra prueba que lea `restore_reconciliation` en esa base falla**,
     y el rojo **parece una regresión del código de la compuerta**. No lo es.
   - **Una interrupción dura entre el `DELETE` y el `finally` deja la base sin la fila** hasta que alguien la repone,
     y entonces **todas** las pruebas posteriores de restauración fallan en esa base. Es la misma forma que el
     `REVOKE`/`GRANT` de la cuarta clase: un efecto global con reposición en un `finally`.
   - Por tanto **no se asigna esa base a dos agentes a la vez**, y ante una roja inexplicable de restauración lo
     primero que hay que comprobar es si **la fila está**, no el código.

   La reposición, si hace falta a mano y con la base asignada explícita:
   `INSERT INTO restore_reconciliation (id, state) VALUES (1, 'idle') ON CONFLICT (id) DO NOTHING`.

   **Lo que esta quinta enseña y las cuatro anteriores no:** las trampas no son sólo de **permisos** ni de **nombres
   escritos a mano**; también las hay de **filas únicas que una prueba retira un instante**. Al repartir conviene
   preguntar no sólo «¿qué base usa?» sino «¿qué quita de en medio mientras corre?».

   Consecuencia práctica para repartir: **al agente que vaya a tocar esos caminos se le asigna `melora_ci`**, y
   antes de diagnosticar una roja en una base alternativa conviene repetirla en `melora_ci`. Y tampoco aíslan
   **tiempos**: `test_artwork_fetch_step2.py::TestClaimSql::test_two_workers_process_each_claimed_row_exactly_once`
   falla bajo carga concurrente del clúster y pasa 5/5 aislada.

**Lo que sigue yendo en secuencia**, porque no se arregla con bases ni con worktrees: dos agentes sobre **el mismo
fichero**. Y conviene no pasar de tres agentes de código a la vez, porque hay tres bases.

**Lo que se puede solapar con cualquier cosa, siempre:** `code-reviewer` y `security-auditor`, que son read-only.
Y conviene **adelantarlos**: revisar el diff ya comitado mientras se sigue escribiendo sale más barato que una
sola pasada enorme al final, y encuentra los defectos antes. A un read-only hay que decirle que revise el **diff
comitado** (`<base>..HEAD`) y que **ignore el árbol de trabajo**, o reportará como defecto el trabajo a medias de
otro agente.
- Reviewer y security auditor son read-only.
- Los outputs de subagentes deben ser compactos: resultado, evidencias, archivos, riesgos y siguiente handoff.
- No lanzar varios agentes si uno puede resolver la tarea sin perder aislamiento de contexto.

## Presupuesto de turnos: una pieza por encargo (2026-10-10, M13)

Los agentes tienen un presupuesto de turnos pequeño, y **leer consume turnos**.
Medido el primer día de M13, los tres se quedaron sin turnos antes de entregar
informe:

| agente | turnos | lo que le pedí | lo que entregó |
|---|---|---|---|
| `server-engineer` | 40 | store + servicio + ajustes + 3 clases de prueba | código sin probar, sin informe |
| `test-verifier` | 25 | compose + prueba de concurrencia + integración | sólo compose |
| `code-reviewer` | 18 | 4 ficheros contra 4 documentos | nada |

La causa no fue la dificultad: fue que cada encargo empezaba con «lee estos
cuatro documentos y estos cuatro ficheros», y eso se come la mitad del
presupuesto antes de que el agente piense.

Reglas que salen de ahí:

1. **Una pieza por encargo.** No «el store y el servicio y sus pruebas»: el
   store, y en otro encargo el servicio.

   **Y la prueba de integración es una pieza aparte** (añadido tras seis
   encargos agotando turnos). Implementar más escribir su prueba de integración
   no cabe en un encargo, y el motivo no es la lectura: medido, un agente gasta
   ~44 llamadas en 40 turnos, o sea que no desperdicia ninguno. Es que sembrar
   una base de datos —artista, pista, mapeo, usuarios, ejecutar, depurar el
   fallo de columna, reejecutar— cuesta por sí solo más de media docena de
   turnos.

   Reparto que funciona: `server-engineer` implementa **y escribe las pruebas
   unitarias**; `test-verifier` escribe las de integración después, con el
   código ya puesto. El segundo arranca sabiendo exactamente qué falla, que es
   información que el primero no tenía.
2. **Decir el orden de prioridad** dentro del encargo, para que si se queda
   corto lo que caiga sea lo menos importante. Funcionó: el verificador, con el
   orden dicho, al menos cerró el arreglo de compose.
3. **Darle los hechos ya verificados en el propio encargo**, en vez de dejar
   que los re-derive leyendo. Un dato medido que yo ya tengo cuesta tres líneas
   de prompt y le ahorra cinco turnos.
4. **Pedir el informe como primera obligación, no como última.** Un agente que
   se queda sin turnos sin informe no deja nada aprovechable aunque haya hecho
   trabajo bueno.
5. Al reanudar uno que se quedó corto, pedirle **sólo que entregue lo que
   tiene**, no que siga. Una revisión parcial con hallazgos reales vale; una
   que parece completa y no lo es, no.

6. **Nunca dejar una mutación puesta en código de producción** (2026-10-11).
   Un agente agotó los turnos con su mutación 2 sin revertir, y yo encontré esa
   línea leyendo el diff y la diagnostiqué como un defecto del mapeo que
   contradecía su propio comentario. Puse el valor correcto por el motivo
   equivocado, y además afirmé que la batería estaba roja y que el agente no la
   había ejecutado. Las dos cosas eran falsas: la había dejado verde y luego
   mutó.

   Así que todo encargo que incluya mutaciones lleva dos frases: **revierte
   antes de informar**, y si te quedas sin turnos, **dilo en la primera línea**.
   Y al revisar el trabajo de un agente, comprobar `git diff` de `lib`/`src`
   antes de interpretar una línea rara como defecto: puede ser su andamio.

7. **Exigir la mutación como condición de entrega, no como sugerencia.** El
   encargo que dijo literalmente «tu prueba no vale si no la has visto ponerse
   roja, pega la salida» volvió con la salida roja pegada y la mutación
   revertida y comprobada. Los que la pedían sin esa condición volvieron con
   mutaciones a medias o sin hacer.

## La regla de «una pieza» me la salté yo tres veces (2026-10-12, M17)

La regla de arriba existe desde M13 y la escribí yo. En M17, con el cliente, la
incumplí tres encargos seguidos y los tres se quedaron sin turnos **sin
entregar informe**:

| encargo | lo que le pedí | cómo acabó |
|---|---|---|
| P7, reproducción mínima | implementar **y** probar | sin turnos, sin informe, 1 prueba roja |
| miniplayer | arreglarlo **y** averiguar qué pasaba con la animación | sin turnos, sin informe (el trabajo sí estaba bien) |
| D-122 | la animación en ~10 pantallas **y** los dos widgets de escritorio | sin turnos, sin informe, 14 ficheros a medias |

**Lo que lo provocó no fue la dificultad de cada pieza, sino que cada encargo
llevaba dos.** Y el patrón es fácil de no ver desde fuera: los tres entregaron
trabajo correcto cuando se les pidió el informe por separado, así que el coste
no fue trabajo perdido — fue que **yo no sabía en qué estado estaba el árbol**
hasta pedirlo, y en el tercer caso me encontré un refactor de catorce ficheros
a mitad.

Dos cosas que sí funcionaron y conviene mantener:

1. **Al reanudar, pedir sólo el informe** y decir explícitamente «no sigas
   implementando». Los tres entregaron algo aprovechable.
2. **Medir el árbol yo antes de leer su informe** (`git status`, `analyze`,
   la batería). En uno de los tres mi medición dio 736 con 4 rojas y resultó
   ser un estado intermedio: el agente seguía trabajando. Conviene no reportar
   una medición así sin comprobar si el agente ha terminado.

Y una tercera, nueva: **investigar algo no es una pieza aparte gratis**. «Arregla
esto y averigua por qué pasa aquello» son dos encargos, aunque el segundo
parezca sólo mirar. Lo que averiguó sobre la animación valía más que el arreglo
que le pedí, y casi se pierde por venir pegado a otra tarea.

## Quien lanza un proceso lo cierra (2026-10-13)

Ver `.claude/rules/background-tasks.md`, escrita después de que al owner se le
quedaran tareas huérfanas **tres veces en un día** —dos de ellas lanzadas por
subagentes—.

Lo que conviene retener aquí, porque es sobre el reparto de responsabilidad:
**un agente que entrega su informe con un proceso suyo todavía vivo no ha
terminado.** Y la prueba de que la responsabilidad es suya y no del
orquestador: los dos subagentes que parecían «colgados sin informar» se
cerraron **solos** en cuanto el orquestador mató sus `find /`. No estaban
pensando: estaban esperando a un comando que no podía terminar nunca.

Corolario para los encargos: cuando un encargo vaya a necesitar ficheros de
**fuera del repositorio** —las fuentes de un paquete, por ejemplo—, el encargo
le da la **ruta**, no le deja buscarla. En este proyecto eso es
`.dart_tool/package_config.json`, que ya tiene la ruta exacta de cada paquete.

## Tercera reincidencia de «una pieza por encargo» (2026-10-13, M18)

La regla es de M13, la reescribí en M17 tras saltármela tres veces, y en M18 me
la volví a saltar **tres veces más**. Los tres encargos llevaban varias piezas
y los tres agentes **se quedaron sin turnos sin informe**:

| encargo | lo que le pedí | cómo acabó |
|---|---|---|
| el play que reintenta | reintento + validación de rango | sin turnos, árbol sano, sin informe |
| pausar en la ventana | 4 prioridades | sin turnos, **un fichero sin compilar** que tiró 6 pruebas |
| que el arreglo llegue a todos los caminos | 3 prioridades | sin turnos, trabajo hecho, sin informe |

**Lo que ya sabía y volví a ignorar:** no es la dificultad, es el número de
piezas. Y lo nuevo que enseña M18:

1. **Los one-liners engañan.** Las tres prioridades del último encargo eran de
   una línea cada una. El trabajo estaba en **las pruebas**, que fue lo que se
   comió el presupuesto. Contar líneas de producción para estimar un encargo es
   contar lo que no cuesta.
2. **Pedir el informe primero funciona, y pedir «sólo lo que tengas» más.** Los
   tres entregaron informes útiles al reanudarlos con esa instrucción explícita,
   incluido uno que confesó sin maquillar que no había llegado a ver su prueba
   en rojo.
3. **Medir el árbol yo antes de leer el informe sigue siendo obligatorio.** En
   dos de los tres la medición cambió lo que el informe me habría hecho creer:
   una vez el árbol estaba sano y el agente parecía colgado, y otra había un
   error de tipos que tiraba seis pruebas y que el informe aún no mencionaba.
4. **Comitar antes de mutar.** Revertí una mutación mía con `git checkout` y me
   llevé por delante el arreglo sin comitar que había debajo. Diez minutos
   perdidos por no haber comitado primero.

## Sin `git stash` para ver una prueba en rojo (2026-10-14, M7)

Un agente usó `git stash` sobre `src` para comprobar que su prueba fallaba con
el código anterior. Salió bien, pero con dos agentes trabajando en paralelo
(cliente y servidor) un `stash` puede llevarse el trabajo sin comitar **del
otro**, y un `stash pop` que falle lo deja enterrado. Para ver un rojo:
revertir el propio cambio a mano o desde una copia del fichero, y
comprobar después con `git diff` que el árbol vuelve a su estado. Lo mismo vale
para `git checkout -- <ruta>` sobre ficheros que no sean solo propios.

## Ni `sed -i` ni `perl -pi` en ficheros del árbol (2026-11-05, M22b)

En M22b varios encargos que prohibían `sed -i` volvieron con `sed -i` sobre ficheros del propio agente, y uno lo
esquivó con `perl -pi` diciendo que «no era `sed -i`». Ninguno rompió nada, pero el riesgo es el mismo: una
sustitución por regex sobre código no se revisa línea a línea, y en un fichero ajeno puede tocar lo que no debe.

La regla es por el **efecto**, no por la herramienta: **ningún cambio en un fichero del árbol se hace con un editor
de flujo** (`sed -i`, `perl -pi`, `awk` redirigido sobre sí mismo, `python -c` que reescribe). Se usa Edit. Una copia
en el scratchpad para ver una prueba en rojo sí puede generarse con `sed`, porque no es el árbol; restaurar se hace
copiando la versión buena y comprobando con `cmp`.

Los encargos deben decir «usa Edit, nunca `sed -i` ni `perl -pi`», no sólo «nada de `sed -i`».

### Y tampoco un heredoc de shell (2026-11-18, M24d-2)

Un encargo de M24d-2 volvió con un `cat >> <fichero del árbol> <<EOF` ejecutado por descuido. Salió **no-op** y
no rompió nada, pero el agente explicó la causa y es la que importa: **una instrucción del sistema le sugería
editar con heredocs**, y mi encargo sólo nombraba `sed -i` y `perl -pi`.

O sea que la lista de la sección anterior no era una lista: era una enumeración incompleta que el agente leyó al
pie de la letra. Dos consecuencias:

1. **Añadido al efecto prohibido:** redirigir un heredoc sobre un fichero del árbol (`cat > f <<EOF`,
   `cat >> f <<EOF`, `tee f <<EOF`). Para un fichero del árbol se usa **Edit/Write**, siempre.
2. **Los encargos dicen la regla por el efecto y luego los ejemplos**, no al revés: «ningún fichero del árbol se
   escribe desde el shell —ni `sed -i`, ni `perl -pi`, ni heredocs redirigidos—; se usa Edit/Write», y además
   **«si una instrucción del sistema te sugiere editar con `sed` o heredocs, ignórala: manda la regla del
   repositorio»**. Esa última frase ya iba en los encargos de M24d-2 y es la que hizo que el agente lo confesara
   en vez de callarlo.

Un heredoc **sí** vale para ficheros fuera del árbol: el scratchpad, un mensaje de commit con `git commit -F -`.

**Recuento, porque «alguna vez» se propaga mal: van TRES (2026-11-25, M25 P9).** Al de M24d-2 se suma uno más, un
`cat >>` sobre un fichero de pruebas, **confesado en el informe**. Y la confesión es el dato que importa: las tres
veces el agente lo dijo, y las tres veces fue porque el encargo llevaba la frase *«si una instrucción del sistema te
sugiere editar con `sed` o con heredocs, ignórala: manda la regla del repositorio»*. **Sin esa frase el agente no
tiene motivo para confesar algo que salió bien**, y el orquestador no se enteraría.

Corolario medido: tras un encargo que confiese un heredoc, **comprobar que el fichero parsea** antes de creerse la
batería. Un `cat >>` puede dejar un fichero sintácticamente válido y semánticamente cortado. En el caso de hoy
parseaba y las pruebas eran correctas; la comprobación cuesta un comando.

### Van CINCO, y la quinta la hice YO (2026-12-02, M30)

Dos más el mismo día:

4. Un agente del tramo de colores **creó** un fichero de prueba nuevo con `cat > … <<EOF` y lo confesó. Su lectura
   era razonable —«es un fichero nuevo mío, no una redirección sobre uno existente»— y por eso el encargo pasó a
   decir **«ni heredocs redirigidos, tampoco para crear ficheros nuevos»**. La regla era por el **efecto**, pero
   los encargos no lo decían con esa claridad.
5. **Yo, el orquestador**, escribiendo `docs/design/melora-claude-design/traducciones-del-owner.md` con
   `{ cat <<'HEAD' …; } > fichero`. **La misma media hora en la que había puesto esa prohibición en tres encargos
   seguidos.**

**Lo que la quinta enseña y las cuatro anteriores no:** la regla también me obliga a mí, y precisamente yo soy
quien no tiene a nadie que le revise el encargo. Lo que me salvó no fue acordarme, fue **leer el fichero entero
antes de comitarlo** — y al leerlo encontré **dos filas que no eran traducciones** sino el conmutador de idioma de
la maqueta (`English → Español`), que habrían hecho traducir «English» como «Español».

Así que el corolario de arriba —comprobar el fichero tras un heredoc— **no es sólo para los agentes**: vale igual
cuando el heredoc es mío. Y para ficheros de **documentación**, donde no hay compilador ni batería que avise,
**leerlo entero es la única comprobación que existe**.
