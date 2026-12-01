# ADR-0017: Custodia de credenciales en MeloraClient

- Status: **Proposed**
- Date: 2026-09-25
- Milestone que lo motiva: **M4** (sesiones, `docs/specifications/m4-sessions.md` §9, paso 6, que
  lo declara bloqueante del trabajo de cliente). Se propone conforme a **D-62**.
- Decisión del owner incorporada: **2026-09-25**, pregunta P4 de `m4-sessions.md` §11.

## Context

M3 dejó el access token **solo en memoria**, y eso bastaba: dura 15 minutos y no hay nada que
reanudar. M4 introduce el refresh token, cuya razón de ser es **sobrevivir al cierre de la app**.
Guardarlo obliga a decidir dónde, y eso es una dependencia nueva y un modelo de amenaza por
plataforma, que `.claude/rules/architecture.md` obliga a registrar antes de introducir.

Lo que ya está decidido y condiciona esto:

- **D-26 / ADR-0006 §6** — refresh rotatorio con detección de reutilización. Un refresh token
  robado es explotable hasta que se use, y su uso delata al ladrón *a posteriori*: el valor de
  protegerlo en reposo es evitar llegar a ese punto.
- **D-28 / ADR-0006 §5** — "Remember this device". Sin persistencia, esa casilla no significa nada.
- **ADR-0006 §10** — nunca secretos en logs. Se extiende aquí: tampoco en disco sin protección.
- **ADR-0015 §5** — sin generación de código en el cliente.
- **ADR-0016 §2** — la red vive confinada en `lib/data/api/`, con una prueba que lo verifica.
- **D-07** — v1 soporta Android y Windows; la arquitectura debe admitir más plataformas después.

## Options considered

### 1. `flutter_secure_storage`

El paquete de referencia. Respalda cada plataforma en su almacén nativo: Keystore en Android,
DPAPI vía `wincrypt` en Windows, Keychain en Apple, y `libsecret` en Linux. Es el camino corto y
el que un revisor externo espera encontrar.

Su punto débil es precisamente Linux: `libsecret` **no es universal**. En un servidor sin sesión
de escritorio, o en un entorno minimalista, no hay *keyring* y el paquete falla. Como Linux no es
plataforma de v1 (D-07), hoy es un caso teórico — pero el cliente de escritorio existe y alguien
lo compilará.

### 2. Cifrado propio sobre un fichero local

Guardar el refresh token cifrado en el directorio de la aplicación, con una clave derivada de algo
del dispositivo. Funciona en cualquier plataforma sin dependencias nuevas.

**Es peor de lo que aparenta, y por eso se descarta.** La clave tendría que vivir en la misma
máquina que el fichero: cualquiera que pueda leer uno puede obtener la otra. Protege contra una
copia descuidada del fichero y contra nada más, mientras aparenta cifrado de verdad. El owner
rechazó explícitamente esta opción el 2026-09-25.

### 3. No persistir nada

Coherente con M3 y sin dependencias. Pero entonces "Remember this device" es una casilla que no
hace nada, y cada arranque exige volver a escribir la contraseña — en una app de música de
escritorio, que se abre y se cierra a diario.

## Decision

1. **`flutter_secure_storage`** como custodia del refresh token, en su versión estable actual.
2. **Solo el refresh token se persiste.** El access token sigue **únicamente en memoria**: dura 15
   minutos, se obtiene del refresh en un instante, y escribirlo multiplicaría la superficie sin
   ganar nada.
3. **Un único punto de acceso**, `lib/data/auth/token_store.dart`. Nadie más conoce el paquete, y
   **una prueba de arquitectura lo comprueba**, igual que las que confinan `dio` a `lib/data/api/`
   y `Platform.` a `LayoutResolver`. Es lo que mantiene reversible esta decisión: si el paquete
   deja de mantenerse, cambia un fichero.
4. **Si el almacén seguro no está disponible, no se persiste nada y se avisa al usuario**
   (decisión del owner, P4). La app funciona con la sesión en memoria y la casilla "Remember this
   device" se muestra como no cumplida, con su motivo. **Nunca** se cae a un fichero en claro, ni a
   un fichero cifrado con una clave que viva en la misma máquina: un fallo del almacén seguro es
   una degradación honesta, no una excusa para inventar uno peor.
5. **La ausencia de almacén se detecta al usarlo, no al arrancar.** Una comprobación previa
   añadiría un camino que puede desincronizarse del real; la escritura es la única prueba fiable
   de que se puede escribir.

   **Precisión de M4 (2026-09-26): colgarse es una forma de ausencia.** Un almacén que no
   contesta —`libsecret` abriendo un diálogo de desbloqueo que nadie atiende— no lanza ninguna
   excepción, así que el punto 4 no se activaba y la espera se propagaba a los tres sitios que la
   esperan: el botón de login, la pantalla de arranque y, a través del refresco de un solo vuelo,
   **toda** petición posterior. Cada operación de `token_store.dart` tiene ahora un plazo máximo
   de 5 s, y agotarlo se trata exactamente igual que un fallo: no se persiste y se avisa.

   **ENMIENDA (2026-12-01, M30): para la LECTURA DE ARRANQUE, colgarse ya NO es una ausencia.**
   La precisión de arriba sigue valiendo **tal cual para escribir y borrar**, que mantienen su plazo
   de 5 s. Lo que cambia es sólo la lectura con la que la app decide si tiene sesión.

   **El caso medido que obliga a enmendarlo.** El 2026-12-01, en el emulador, la **primera** llamada
   al almacén seguro de Android tardó **10-12 s** (inicialización del cifrado). Con el plazo de 5 s,
   la lectura del refresh token devolvía `null`, `resume()` lo leía como «no hay credencial» y la app
   arrancaba en **«Connect to your server»** —el estado *desconectado*, ni siquiera el login— **con la
   sesión intacta en disco**. O sea que la regla «colgarse es una ausencia», que se escribió para que
   un almacén colgado no bloqueara la app, aquí producía justo el daño que el punto 4 quiere evitar:
   **una degradación deshonesta**, porque le decía al usuario que no tenía sesión cuando sí la tenía.
   El defecto **no era de M30**: se reprodujo en el commit anterior.

   **Lo que se decide (el owner, 2026-12-01):** «tardó» y «no hay» dejan de ser el mismo resultado.
   La lectura de arranque devuelve un tipo con **tres** casos —encontrada, ausente, **ilegible**— y:

   - **ilegible no borra nada** y lleva a un aviso persistente con «Try again», no al estado
     desconectado;
   - **ausente sigue llevando al login sin esperar**, para que un usuario sin sesión no quede
     atrapado esperando a un almacén que no le importa;
   - una **excepción** del almacén sigue siendo «no disponible», es decir, el punto 4 sin cambios.

   **El plazo no se alarga, se reparte:** tres ventanas de los mismos 5 s sobre **la misma** llamada
   —no tres llamadas, que se encolarían detrás de la lenta—, o sea 15 s por clave **sólo** si el
   almacén está lento. Un almacén sano contesta al instante y no espera nada.

   **Lo que esta enmienda acepta:** un almacén realmente colgado retiene la cola de lecturas hasta
   15 s. Es peor que fallar rápido y mejor que perder la sesión en silencio, que es el intercambio que
   el owner eligió.

   **CORRECCIÓN (2026-12-01, medida en la revisión y en la auditoría de cierre de M30).** Los dos
   párrafos de arriba decían dos cosas que no son ciertas tal como quedó el código, y las dos las
   escribí yo:

   - **No son 15 s, son hasta 30 s.** `readStoredSession` lee **dos** claves **en serie** (el refresh
     token y la información de reanudación), y cada una tiene sus tres ventanas. El peor caso en el
     que llegan a leerse las dos es 15 s + 15 s.
   - **No afecta sólo a «la lectura de arranque».** Las tres ventanas viven en `_readKeyOutcome`, del
     que cuelga **`_readKey`**, así que valen también para `readRefreshToken`, `readResumeInfo`,
     `readDeviceId` y `readLastServerUrl`, **durante toda la vida de la app**. Una lectura colgada en
     plena sesión retiene la cola `_enqueue` hasta 15 s y las escrituras esperan detrás.

   Se deja así **a propósito**: el defecto que la enmienda arregla era exactamente un almacén
   **lento**, y un almacén lento lo es igual en mitad de la sesión que al arrancar. Lo que no era
   aceptable es que el documento dijera otra cosa.
6. **Borrado en el cierre de sesión y en la revocación.** Cerrar sesión, que el servidor revoque la
   sesión, o detectar reutilización, borran el token del almacén. Un refresh token que sobrevive a
   su propia revocación no sirve para entrar, pero sí para confundir un diagnóstico.
7. **Nada de esto viaja a los logs**, ni el token ni su presencia o ausencia por usuario.
8. **Sin generación de código**, coherente con ADR-0015 §5.

## Rationale

- **La alternativa "buena y propia" es la trampa clásica de la criptografía aplicada.** Un fichero
  cifrado con una clave guardada al lado es un fichero en claro con pasos extra; lo peligroso no es
  que proteja poco, es que *parece* que protege. Delegar en el almacén del sistema pone la clave
  donde el sistema operativo puede protegerla con el arranque seguro y el desbloqueo del usuario, y
  eso una app no lo puede replicar.
- **Fallar de forma visible en Linux es preferible a fallar en silencio.** La opción tentadora era
  un respaldo automático a fichero cuando no hay *keyring*: el usuario no se entera, la casilla
  parece cumplida y la credencial de larga duración queda peor protegida justo en la plataforma
  donde el usuario creyó que todo iba bien. El owner eligió avisar.
- **Confinar la dependencia es lo que hace la decisión reversible**, y la prueba de arquitectura es
  lo que impide que la frontera se erosione. Este proyecto ya ha visto tres comprobaciones de
  seguridad aprobando estando ciegas: la de este confinamiento debe vigilar el invariante —nadie
  fuera de `lib/data/auth/` lee o escribe credenciales persistentes— y no el nombre del paquete.
- **No persistir el access token** no es ahorro: es que su vida útil es más corta que el tiempo que
  tardaría alguien en aprovechar haberlo leído del disco, así que escribirlo es coste sin beneficio.

## Consequences

### Positive

- "Remember this device" pasa a significar algo, y lo que significa es verificable.
- La credencial de larga duración queda bajo la protección del sistema operativo, no bajo una
  invención propia.
- El día que el paquete estorbe, cambia `token_store.dart` y ninguna pantalla se entera.

### Negative / trade-offs

- Una dependencia más, con código nativo por plataforma: es la clase de dependencia que rompe en
  actualizaciones del SDK, y hay que seguir sus versiones mayores.
- En Linux sin `libsecret` la experiencia es peor **a propósito**: hay que escribir la contraseña
  en cada arranque. Es una decisión consciente, y estará documentada donde el usuario la vea.
- Probar el almacén real exige un dispositivo o un entorno con almacén; en pruebas se usa un doble,
  así que **lo que la batería verifica es el contrato de `token_store.dart`, no el almacén nativo**.
  Esa diferencia queda anotada como limitación conocida, no disimulada.

## Validation / revisit trigger

Se reconsidera esta decisión si:

- `flutter_secure_storage` deja de recibir mantenimiento o rompe compatibilidad de forma que cueste
  más que hablar con cada almacén nativo directamente;
- Linux pasa a ser plataforma soportada de verdad, momento en el que la degradación del punto 4
  deja de ser aceptable y hay que decidir un respaldo real;
- aparece la necesidad de guardar algo más que el refresh token, lo que obligaría a revisar el
  punto 2 y el modelo de amenaza entero;
- la prueba de arquitectura que confina el paquete empieza a necesitar excepciones: sería señal de
  que la frontera del punto 3 está mal puesta, no de que haya que relajar la prueba.

## Enmienda M27 (2026-10-26): la caché de carátulas en disco

**Qué cambia.** ADR-0030, aceptado por el owner (D-249), pide una caché de carátulas en disco
(`lib/ui/artwork_provider.dart`, `path_provider` directo). La prueba `secure_storage_confinement_test.dart`
prohibía cualquier escritura a disco y `path_provider` fuera de `token_store.dart`. Esa prohibición era
un **atajo** para vigilar el invariante del punto 3 (*nadie fuera de `token_store.dart` custodia
credenciales persistentes*), no el invariante.

El disparador de revisión de este ADR avisa de que una excepción en la prueba puede ser señal de que la
frontera está mal puesta. Revisado: **la frontera sigue bien**. La caché guarda **bytes de imagen**,
nunca una credencial. ADR-0030 obliga a que no guarde la URL ni el ticket (la clave es
`(artwork_id, perfil)`).

**Decisión (del orquestador, consecuencia de D-249):** una **segunda exención, por fichero y acotada**,
para `lib/ui/artwork_provider.dart`. Puede importar `path_provider` y escribir **bytes**, con tres
límites que vigila la misma prueba:
1. no importa `flutter_secure_storage`, `token_store.dart` ni nada de `lib/data/auth/`;
2. no usa `writeAsString` ni `openWrite`: sólo bytes de imagen, ningún texto;
3. la exención es por fichero, como la del custodio: otro fichero que escriba a disco sigue siendo
   violación.

El invariante del punto 3 no cambia. La caché se borra al cerrar sesión (D-249).

## Enmienda al punto 4 (2026-10-30, M29, D-300)

Un fallo al borrar la credencial no impide salir, y se avisa al usuario. Decidido por el owner: un «Sign out» que no saca a nadie
es peor, justo cuando alguien puede querer irse de un aparato prestado.
