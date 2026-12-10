# ADR-0051: Usuario del contenedor ajustable con `PUID`/`PGID`

- Status: Accepted (2026-12-04, D-436)
- Date: 2026-12-04
- Relacionado: D-434 (respuesta a Q4 de `docs/specifications/m26-hardening.md` §6), M26 P2 opciones 1-3, ADR-0044
  (copias), ADR-0048 (contraseñas internas), ADR-0010 §3.1 (imágenes `api`/`worker`).

## Context

**Medido** (M26 P1a, `MeloraServer/tests/e2e/repro_zimaos/media_host_folder_test.py:108-148`, Linux ext4 en la VM de
Docker):
- La imagen corre como UID/GID 999 fijos (`MeloraServer/Dockerfile:76-77`, `USER melora` en `:91`, `:135`, `:194`).
- Con `/data/media` cambiado a una carpeta del anfitrión **todo arranca, siempre, sin aviso**. Con la carpeta de root
  0755, de UID 1000 0755 o inexistente (Docker la crea como root), el worker recibe `Permission denied` al escribir
  (`:89`) y el fallo sólo aparece al descargar. Con la carpeta de UID 999 funciona.
- Si el montaje cambia sólo en `api` o sólo en `worker` (ZimaOS edita por servicio), cada uno ve un almacén distinto
  sin aviso: el worker descarga y la api no ve nada (casos 6 y 7).
- Al pasar de volumen a carpeta, las pistas viejas quedan en el volumen antiguo y dejan de verse sin aviso (caso 5).

**Estado del despliegue** (leído, `MeloraServer/deploy/docker-compose.yml`):
- **Volúmenes con nombre**: `media`, `artwork`, `cache`, `instance`, `keyring`, `backups`, `toolchain` (`:384-392`).
  Las instalaciones existentes, la del owner incluida, los tienen con ficheros de UID 999.
- **Copias en el anfitrión**: `/backups` puede ser un bind del anfitrión con `MELORA_BACKUP_HOST_PATH` (`:121`,
  `:151`).
- **`restore`**: **sustituye el `ENTRYPOINT`** de la imagen (`:136`) y monta con escritura `media`, `artwork` e
  `instance` (`:146-148`).
- **El ancla común**: `x-melora-database-env` (`:36`) la heredan también `postgres` (`:53`), `api` (`:82`), `restore`
  (`:141`) y `worker` (`:162`).
- **Propietario 999 dentro de la imagen**:
  - `/data/tmp` (`Dockerfile:78-79`), que es la zona de trabajo del worker (`acquisition/worker.py:103`) y no un
    volumen;
  - `/backups` (`:132-134`);
  - `/opt/toolchain` (`:192`), que es de sólo lectura en ejecución porque el binario de la imagen «nunca se toca»
    (`acquisition/ytdlp_toolchain.py:12`);
  - y `/app/.venv` (`:85`), dentro del home `/app` de `melora` (`:77`).
- **`usermod`/`groupmod` en la base**: `groupadd`/`useradd` funcionan en `python:3.12-slim` (`Dockerfile:76-77`), así
  que el paquete que trae `usermod`/`groupmod` está presente. Es medido indirectamente: el build pasa.

**Inferido, sin medir ni consultar fuentes en esta redacción** (no se abrió la web):
- **Medido después (2026-12-04)**: `/usr/bin/setpriv` está en la imagen `melora-api`; `gosu`, `su-exec` y `usermod`
  no aparecen en el `PATH` del usuario `melora` (`command -v`). Si `usermod` hiciera falta, se mide como root en P2.
- `usermod -u` re-`chown`a los ficheros del home del usuario. Con el home en `/app` recorrería `/app/.venv` en cada
  contenedor nuevo con `PUID` distinto de 999 y, sobre overlay2, copiaría cada fichero a la capa del contenedor.
- linuxserver.io, de memoria y con los enlaces sin abrir:
  - arranca como root con s6-overlay;
  - en `init-adduser` hace `groupmod -o -g $PGID abc` y `usermod -o -u $PUID abc`;
  - re-`chown`a sus carpetas internas (`/config`, `/app`, `/defaults`), no las de datos del usuario;
  - ejecuta los servicios con `s6-setuidgid abc`;
  - admite arranque con `--user` sin ajuste.

  Enlaces: <https://docs.linuxserver.io/general/understanding-puid-and-pgid/> y
  <https://docs.linuxserver.io/misc/non-root/>.
- La imagen oficial de `postgres` usa `gosu` (Debian) y `su-exec` (Alpine) para bajar privilegios.
- CasaOS/ZimaOS ofrecen `$PUID`/`$PGID` para interpolar en el compose, normalmente con el valor 1000. Sin verificar:
  no se prueba en ZimaOS (D-434).

## Options considered

1. **Mecanismo**
   - a) Envoltorio `sh` como `ENTRYPOINT`.
     - Arranca como root.
     - Pone el UID/GID de `melora` en `/etc/passwd`/`/etc/group`.
     - Ajusta la propiedad (punto 3).
     - Ejecuta `setpriv --reuid=melora --regid=melora --init-groups --no-new-privs --inh-caps=-all
       --bounding-set=-all -- "$@"`.
   - b) Lo mismo con `gosu`. Es un binario más, de Go, con su propio ciclo de CVE.
   - c) `setpriv` con ids numéricos, sin entrada en `/etc/passwd`.
     - Funciona con el sistema de ficheros raíz en sólo lectura.
     - Pero `getpwuid()` falla para el nuevo UID, y libpq (`pg_dump`) y `getpass` lo consultan en algunos caminos.
   - d) s6-overlay, como linuxserver.io. Es un supervisor entero para un proceso por contenedor que ya supervisa
     Docker.
2. **Defecto sin `PUID`/`PGID`:** 999, como hoy, o 1000.
3. **Propiedad:** re-`chown` de todo lo montado, de nada, o sólo de lo que se demuestra que es de Melora.
4. **Comprobación de arranque:** fallar o avisar.
5. **Montajes distintos:** marca con el id de instancia, o testigo por arranque guardado también en la base.
6. **Pistas en el volumen viejo:** sólo documentar, recorrer todo el catálogo, o detección barata.

## Decision

### 1. Mecanismo: opción a, con `setpriv`
- La imagen termina con `USER root` y `ENTRYPOINT ["melora-entrypoint"]`.
  - Es un `sh` corto que se ejecuta **antes de cualquier código de Melora**.
  - El `CMD` es `melora api` o `melora worker`.
- **El cambio de UID/GID no usa `usermod -u`**, por el re-`chown` del home (inferido). Dos salidas válidas:
  - mover el home de `melora` a un directorio vacío y fijar `HOME=/app` por entorno;
  - o reescribir sólo la línea de `melora` en `/etc/passwd` y `/etc/group`.

  P2 mide `usermod` y elige. El requisito es que **no se toque `/app` ni `/opt/toolchain`**, que basta con que sean
  legibles por cualquiera.
- **UID efectivo distinto de 0** (`user:` en el compose, Docker sin root o Podman):
  - el envoltorio no ajusta nada ni hace `chown`, y ejecuta directamente;
  - la comprobación del punto 4 es la única red;
  - es el modo sin root que también ofrece linuxserver.io.
- Si no se puede escribir `/etc/passwd`, por ejemplo con `read_only: true`, el arranque **falla** con un mensaje que
  propone `user: "PUID:PGID"`. No hay camino silencioso.
- **`restore`** pasa a `entrypoint: ["melora-entrypoint", "melora", "restore"]` y recibe los mismos `PUID`/`PGID`. Sin
  eso, correría como root y dejaría ficheros de root en `media`, `artwork` e `instance`.
- **Un ancla nueva solo de Melora**, `x-melora-user-env`, lleva `PUID`/`PGID` a `api`, `worker` y `restore`.
  - No van en `x-melora-database-env`, porque esa ancla la hereda `postgres` (`docker-compose.yml:53`).
  - El ancla **no impide** la divergencia en ZimaOS, que edita por servicio. Lo que la detecta es la comparación de
    UID del punto 5.
- **`docker compose exec`** pasa a entrar como root. `PARAMETERS.md` indica `exec --user melora`.
- Una prueba de arquitectura vigila que todo servicio de Melora del compose pasa por `melora-entrypoint`.

### 2. Defecto: 1000 en el compose publicado (decisión del owner, D-436)
- El compose de despliegue lleva `PUID: ${PUID:-1000}` y `PGID: ${PGID:-1000}`. Es el UID del usuario típico de un
  NAS/ZimaOS, así que cambiar la carpeta de pistas a una suya funciona sin tocar nada.
- La **imagen**, sin `PUID`/`PGID` en el entorno (otro compose, `docker run` a mano), sigue siendo 999:999.
- Una instalación existente con el compose publicado pasa de 999 a 1000 al actualizar: el primer arranque re-`chown`a
  una vez sus volúmenes internos (punto 3) y `media`/`/backups` sólo si se demuestra que son volumen con nombre. Ese
  arranque es más lento; los siguientes, un `stat`.
- **Valores admitidos**:
  - un entero en `1..2^31-1`; `0` se rechaza;
  - si sólo se define uno, el otro toma su mismo valor.

  Cualquier otro valor hace que el arranque falle con la variable nombrada.

### 3. Propiedad: sólo se re-`chown`a lo que es de Melora, y se demuestra
- **Lo interno, siempre que el UID cambie.** Cada contenedor ajusta **sólo sus montajes y rutas con escritura**:
  - `api`: `artwork`, `cache`, `instance`, `keyring`, `/data/tmp` y `/backups` cuando es el volumen;
  - `worker`: `toolchain`, `cache` y `/data/tmp`;
  - `restore`: `artwork`, `instance` y `media` cuando es el volumen. Usa la misma regla que los demás y la misma
    comprobación del punto 4 antes de escribir.

  `/data/tmp` es local a cada contenedor y está vacío o casi.
- **Es idempotente y barato en el caso normal.**
  - Si la raíz ya es `PUID:PGID`, no se hace nada: un `stat`.
  - Si no, `find <raíz> -mindepth 1 \( ! -user PUID -o ! -group PGID \) -exec chown -h PUID:PGID {} +`, y **la raíz
    se cambia al final**. Si se interrumpe, el siguiente arranque retoma.
  - Si dos contenedores comparten un volumen (`cache`), los dos lo hacen y no se pisan, porque el resultado es el
    mismo. Si sus `PUID` difieren, se pisarían en cada arranque; lo detecta el punto 5.
- **Coste.** El recorrido completo sólo se paga al cambiar el UID. Con muchas carátulas son decenas de miles de inodos.
  - Inferido: segundos en ext4 local y más en un disco de red.
  - Se registra el inicio, el fin y el número de entradas.
  - En la primera vez, el `start_period: 60s` de `api` (`docker-compose.yml:126`) puede quedarse corto. Eso retrasa al
    `worker` (`:159-160`) pero no mata nada.
- **`media` y `/backups`: nunca un `chown` de una carpeta del anfitrión.**
  - **Enmendado por ADR-0053 D10 (D-458, 2026-12-10):** excepción acotada. Si la **raíz** montada está **vacía y es de
    root**, se le pone el dueño de Melora; nunca recursivo y nunca una carpeta con contenido.
  - Sólo se re-`chown`an si `/proc/self/mountinfo` demuestra que son un **volumen con nombre**: la raíz del montaje
    acaba en `/volumes/<nombre>/_data`.
  - Ante la duda, no se toca nada y sólo se comprueba el acceso (punto 4).
  - El discriminador es **inferido**: P2 lo mide en Linux y en Docker Desktop, con volumen y con bind, antes de
    usarlo.
  - Sin él, una instalación con `media` en volumen que define `PUID` quedaría parada por la comprobación.
- **Ficheros de contraseñas (ADR-0048).** Este ADR **impone a su implementación (M26 P7a)** dos requisitos:
  - el fichero `password` es legible por cualquier UID (`0444`) y la raíz de su volumen es atravesable (`0755`);
  - no depende de `PUID`.

  Motivo: la separación entre roles la dan los montajes, no el modo (ADR-0048, «Montajes»). Así ADR-0048 no necesita
  conocer `PUID`, y su revisión pendiente («Negative», última viñeta) queda resuelta por este requisito.
- **`postgres` no se toca**: es una imagen oficial con su propio usuario.

### 4. Comprobación de arranque: falla, no avisa
- **Cuándo se hace**: tras bajar privilegios y antes de servir o de reclamar jobs.
- **Qué comprueba**:
  - `api`: puede **listar** `/data/media` y **escribir** en `/backups`;
  - `worker` y `restore`: pueden **escribir** en `/data/media`.

  Escribir se comprueba creando y borrando un fichero temporal en la raíz.
- **Si falla**, el proceso termina con código distinto de 0 y un mensaje con:
  - la ruta, y el propietario y el modo de su raíz;
  - el UID/GID efectivo;
  - las dos órdenes que lo arreglan: `PUID=<propietario> PGID=<grupo>` o `chown <uid>:<gid> <ruta en el anfitrión>`.
- **Por qué falla en vez de avisar**: hoy el fallo es silencioso y tardío (medido). Un contenedor que se reinicia con
  el motivo en el registro se ve en ZimaOS; un servicio «sano» que no descarga, no.
- **Excepción: `/backups` avisa y no tumba** (decisión del owner, D-436). Si la `api` no puede escribir en `/backups`,
  arranca igual: Administración muestra un aviso persistente con el mismo contenido del mensaje de arriba, y cada
  copia falla con ese mensaje hasta que la carpeta vuelva a poder escribirse. La música no depende de una función
  secundaria como un disco de copias desconectado.

### 5. Montajes distintos: testigo por arranque, aviso sin bloquear
- **No sirve una marca con el id de instancia** (`security_journal_state.instance_id`, `writer.py:491`). El volumen
  viejo conserva una marca con **el mismo** id, así que en el caso 6, medido, la api seguiría viéndola.
- **El testigo es por arranque.** El `worker`, tras el punto 4, genera un valor aleatorio y lo guarda en dos sitios:
  - `/data/media/.melora-store`;
  - una fila única escribible por `melora_worker`. Es una migración nueva y su tabla se decide en P2.

  **Orden**: primero el fichero (escritura atómica con renombrado), después la fila. Así la ventana en la que no
  coinciden es «fichero nuevo, fila vieja».
- **La `api` no puede exigirlo al arrancar**: en el primer arranque el `worker` espera a que la `api` esté sana
  (`docker-compose.yml:159-160`).
- **Comparación.** La `api` compara el fichero con la fila al servir `/admin/status` y en una comprobación periódica.
  - Sólo avisa si **no coinciden en dos lecturas separadas al menos un intervalo de latido**. Eso absorbe la ventana
    de un reinicio del `worker`.
  - El aviso va a `/admin/status` y una línea al registro, una vez por cambio de estado.
  - Si la fila aún no tiene testigo, porque el `worker` no ha arrancado nunca: estado «pendiente», sin aviso.
- **UID/GID.** La misma fila guarda el UID/GID efectivo del `worker`. La `api` avisa si difiere del suyo, que es el
  síntoma de un `PUID` editado sólo en un servicio.

### 6. Pistas en el volumen viejo: detección barata y documentación
- **Cuándo mira**: en el arranque, **antes** de escribir su testigo. Si falta `/data/media/.melora-store` y la base
  tiene activos de audio, el `worker` hace `stat` de una muestra acotada de rutas de activos (p. ej. 20).
- **Si faltan todas**, lo registra y lo publica en `/admin/status`: «el almacén parece nuevo; N pistas del catálogo
  apuntan a ficheros que no están aquí», con el enlace a `PARAMETERS.md`.
  - **Avisa y no bloquea**, porque puede ser una mudanza en curso.
- **Coste**: O(1) por arranque. Un recorrido completo sería O(pistas) en cada arranque por un caso que pasa una vez.
- **Documentación**: `PARAMETERS.md` (P19) explica cómo mover el contenido del volumen a la carpeta.

## Rationale
- **a frente a b y d:** no añade binarios ni supervisor. `setpriv` sale de la base; si P2 mide que no está, se usa
  `gosu` de apt y se anota aquí.
- **a frente a c:** mantener la entrada en `/etc/passwd` evita fallos de `getpwuid()` en libpq y en Python.
- **Defecto 1000 en el compose:** el owner prioriza que el caso común (carpeta de su usuario en el NAS) funcione sin
  tocar nada, a cambio de un re-`chown` único de los volúmenes internos al actualizar.
- **«Nunca los datos del usuario»:** es el mismo límite que traza linuxserver.io. Un `chown` de una carpeta compartida
  con Samba u otra app le quita el acceso a terceros.
- **Fallar en el punto 4:** convierte el fallo medido, silencioso y tardío, en uno inmediato y explicado.
- **Avisar en los puntos 5 y 6:** bloquear daría falsos positivos legítimos, como el primer arranque o una mudanza en
  curso.

## Consequences
### Positive
- Una carpeta del anfitrión de otro usuario funciona con `PUID`/`PGID`, y si no, el arranque lo explica.
- Las instalaciones existentes se adaptan solas al actualizar, con un primer arranque más lento.
- Las divergencias entre servicios dejan de ser silenciosas.

### Negative / trade-offs
- **Los contenedores arrancan como root.**
  - Si alguien sustituye el `ENTRYPOINT`, se pierde la defensa de `USER melora`; hoy `restore` lo hace y hay que
    cambiarlo.
  - `docker compose exec` entra como root.
- Tras cambiar el UID, el primer arranque puede tardar por el `chown` de `artwork`.
- Hay una migración nueva para el testigo y un fichero oculto en la carpeta de pistas.
- El discriminador volumen/bind depende de cómo dispone los volúmenes el controlador `local` de Docker. Si cambia, se
  cae al modo seguro: no tocar y comprobar.
- **Riesgo aceptado (auditoría del 2026-12-04):** una carpeta del anfitrión cuya ruta case con `*/volumes/*/_data`
  (p. ej. `/srv/volumes/x/_data`) montada en `/data/media` o `/backups` se tomaría por volumen y se le cambiaría el
  propietario. Sólo depende de cómo nombre el operador sus carpetas, no hay atacante; `PARAMETERS.md` lo advierte.

## Validation / revisit trigger
Se vuelve a este ADR antes de implementar si P2 mide que:
- `setpriv` no está en la base;
- `usermod -u` no re-`chown`a el home, porque entonces se simplifica;
- o el discriminador de `mountinfo` no distingue volumen de bind en Linux o en Docker Desktop.

Después, se revisa si ZimaOS inyecta `PUID` de otra forma o si se pide `read_only: true` en el compose.
