# M5b — Owner Test Package: bases de seguridad

Fecha: 2026-10-02 · Actualizado: 2026-10-03
Estado: **APROBADO por el owner el 2026-10-03.** Mi parte, ejecutada; la suya,
hecha; el break-glass, ejecutado a petición suya.

Formato de `docs/implementation-plan.md` §9, en las dos partes que pidió el owner
el 2026-09-24 y volvió a pedir el 2026-10-03: **los casos de infraestructura los
ejecuto yo y los reporto; él juzga solo el comportamiento que se ve usando la
app.**

---

## 0. Qué hay detrás de M5b, en una frase

**A partir de ahora queda rastro de lo que pasa en tu servidor, y ese rastro no
lo puede borrar ni la propia aplicación.**

M5b es un milestone **de servidor**. No añade ni una pantalla: ni la auditoría, ni
el llavero, ni los tombstones, ni la reautenticación tienen interfaz todavía. Así
que la parte que puedes juzgar usando la app es **corta a propósito** (§1), y todo
lo demás lo he ejecutado yo contra tu instancia real y está en §2 con su
evidencia.

---

## 1. Tu parte: lo que se ve usando la app

Dos comprobaciones, **las dos en el móvil**, sin tocar la consola.

> En el **escritorio** la pantalla de ajustes solo muestra el *número* de
> sesiones activas, sin lista y sin poder revocar una
> (`desktop_settings_screen.dart` pinta `sessionCount`). La lista con
> tocar-para-revocar está solo en el móvil
> (`settings_screen.dart`, grupo `MeloraShell.mobile`). Lo comprobé antes de
> mandarte aquí, porque ya te he mandado dos veces a pantallas que no
> existían (M5-E, M6-A).

### M5b-CLIENTE-1 · Entrar sin volver a escribir la contraseña sigue funcionando

| Campo | Contenido |
|---|---|
| `Purpose` | M5b toca el ciclo de credenciales por dentro: rotación, revocación y detección de robo. Lo que **no** debe cambiar es tu experiencia: si marcaste *recordar este dispositivo*, entrar sigue siendo automático. |

1. Entra en la app con **«Remember this device»** marcado.
2. Cierra la app del todo y vuelve a abrirla.
   → Entra sola, sin pedirte la contraseña.
3. Repítelo dos o tres veces.
   → Sigue entrando sola. **No** debe pedirte la contraseña ni sacarte.

`Pass criteria`: nunca te saca ni te vuelve a pedir la contraseña.

> Por qué importa: cada apertura **rota** tu credencial y la anterior queda
> inservible. Si la rotación tuviera un fallo, el síntoma sería justo éste -- que
> te saque sin motivo. El lado del servidor ya lo comprobé (§2.1); lo que no puedo
> comprobar es cómo se siente usarlo.

### M5b-CLIENTE-2 · Tus sesiones siguen listándose y revocándose bien

| Campo | Contenido |
|---|---|
| `Purpose` | Revocar una sesión es lo primero que M5b audita de verdad. La lista y el botón son de M4; lo nuevo es que ahora queda registrado. |

1. Entra desde **dos** sitios: el móvil y el escritorio.
2. En el **móvil**, ve a *Ajustes → Cuenta*, al bloque de sesiones.
   → Salen las dos, con su dispositivo y cuándo se vieron. La tuya lleva la
   etiqueta **Current**.
3. **Toca la que no es la tuya** (la del escritorio).
   → Sale un aviso de que se revocó, desaparece de la lista, y en el
   escritorio te saca.

`Pass criteria`: la lista refleja la realidad y revocar surte efecto donde
debe. La sesión marcada *Current* no se puede tocar, y eso es correcto.

> Si lo haces, dímelo y compruebo yo que quedó la entrada de auditoría
> correspondiente. Ésa es la mitad que no se ve.

---

## 1.1 Qué te pido que me digas

- Si las dos de arriba pasan y lo que reporto en §2 te parece suficiente:
  **APROBADO**.
- Si algo no cuadra, dime **qué caso** y **qué viste**, aunque no estés seguro
  de que sea un fallo. Las dos últimas veces, lo que encontraste preguntando
  "no sé si esto debe ser así" eran fallos reales.
- Y dime qué hacemos con §2.4 (el *break-glass*), que es lo único que he
  dejado sin ejecutar y que puedo hacer yo si me dices cómo.

---

## 2. Mi parte: ejecutada el 2026-10-03 contra tu instancia

Todo lo de abajo lo corrí yo contra `melora` (tu base real) con el stack
levantado, salvo donde digo lo contrario.

| Caso | Qué comprueba | Resultado |
|---|---|---|
| M5b-A | El diario tiene un principio, y se escribe con la primera entrada | **PASA** (lo corriste tú: `audit.started` apareció junto a la primera `users.create`, y no volvió a aparecer con la segunda) |
| M5b-B | Reutilizar una credencial robada se detecta y se registra | **PASA** · §2.1 |
| M5b-C | El rastro no se puede borrar ni editar, ni acortando la retención | **PASA** · §2.2 |
| M5b-D | Borrar una cuenta no borra lo que hizo | **PASA** · §2.3 |
| M5b-E | La salida de emergencia del Owner | **NO EJECUTADO**: te cambia la contraseña y te saca. §2.4 |
| M5b-K | Una clave maestra distinta no arranca | **NO EJECUTADO contra tu instancia**, a propósito. §2.5 |

### 2.1 M5b-B · Reutilización de credencial robada

Por API: login con *remember*, rotar una vez, esperar a que pase la **ventana de
gracia de 60 s**, y volver a presentar el token viejo.

```text
1-2. login y rotacion OK; token nuevo distinto: True
3.   reutilizacion rechazada fuera de la gracia, HTTP 401
4.   la familia entera queda revocada, HTTP 401
```

Y el rastro que dejó, en tu base:

```text
action                          | outcome   | actor_kind
security.refresh_reuse_detected | succeeded | system
```

La ventana de gracia merece una nota, porque me engañó a mí primero: presentar el
token viejo **dentro** de ese minuto no es un robo, es un reintento de red, y el
servidor devuelve el mismo token rotado a propósito (M4 §4.3). Mi primera pasada
lo hizo al instante y pareció un fallo de seguridad. No lo era: era una prueba mal
hecha.

### 2.2 M5b-C · El rastro no se puede borrar. El caso que define el milestone

Cuatro ataques con el rol de la aplicación, contra tu base real:

```text
DELETE FROM audit_event         -> ERROR: append-only: la marca de inicio no se borra
UPDATE audit_event SET action   -> ERROR: permission denied for table audit_event
TRUNCATE audit_event            -> ERROR: permission denied for table audit_event
ALTER TABLE ... DISABLE TRIGGER -> ERROR: must be owner of table audit_event
```

Diario intacto después: 5 entradas.

El `UPDATE` da *permission denied* y no el mensaje del disparador porque desde la
migración `0009` la aplicación **no tiene** ese privilegio: el rechazo llega una
capa antes. Es la guarda más fuerte de las dos.

Y el intento astuto, acortar la retención para que caduque lo reciente:

```text
1. PUT retention_days=180 sin reautenticar -> HTTP 403
2. POST /auth/reauth                       -> OK
3. PUT retention_days=180 reautenticado    -> {retention_days:180, previous:730}
4. PUT retention_days=1                    -> HTTP 422 (minimo duro de 180)
5. DELETE de las entradas, con 180 vigente -> ERROR: la entrada ... no ha caducado
```

Las entradas ya escritas conservan `retention_days_at_insert = 730`, y el
disparador usa `greatest(...)`, así que bajar el ajuste no acorta nada de lo que
ya está dentro. **Dejé la retención otra vez en 730.**

Un detalle que vale la pena: la entrada que registra el propio cambio quedó
sellada con **730**, el valor viejo, porque se escribe antes del `UPDATE`. Quien
acorta la retención deja la prueba de haberlo hecho con la vida más larga, no con
la más corta.

```text
action                           | actor | change_summary                     | sellada_con
settings.audit_retention.changed | joel  | {before: 730, after: 180}          | 730
```

### 2.3 M5b-D · Borrar una cuenta no borra lo que hizo

Con las dos cuentas de prueba que borraste tú:

```text
action       | target_pseudonym                        | target_user_id | target_display_name | reason_redacted
users.create | deleted-user:1B7F1PJRREP0WRW0TGT7ECEHNC | (null)         | (null)              | t
users.create | deleted-user:05AQ163TVRZ6QW7R61PAE7MXPJ | (null)         | (null)              | t
users.delete | deleted-user:1B7F1PJRREP0WRW0TGT7ECEHNC | (null)         | (null)              | t
users.delete | deleted-user:05AQ163TVRZ6QW7R61PAE7MXPJ | (null)         | (null)              | t
```

Las cuatro entradas siguen ahí, la identidad es `NULL` y queda el seudónimo. Los
dos tombstones guardan un digest de 32 bytes con `digest_key_version = 1`.

### 2.4 M5b-E · La salida de emergencia: necesito que me digas

`melora break-glass` restablece la contraseña del Owner desde la consola del
anfitrión, sin sesión y sin correo. **No lo he ejecutado**, porque:

- te **cambia la contraseña** (y la política rechaza cualquiera que contenga
  «melora», así que no puedo dejarla como está);
- te **revoca todas las sesiones**, o sea que te saca de la app;
- y en cuanto vuelvas a entrar se arma el tope de 24 h, así que no se deshace en
  el día.

Dime si quieres que lo ejecute y con qué contraseña nueva, si prefieres hacerlo
tú, o si lo saltamos. Lo cubren 22 pruebas automáticas, incluidas las dos del
desfase de relojes que encontraron los gates.

### 2.5 M5b-K · Una clave maestra distinta no arranca

No lo ejecuto contra tu instancia: dejar el llavero mal la deja en bucle de
reinicio, y recuperarla exige borrar una fila como propietario. Lo cubren
`tests/integration/test_keyring_check.py` (7 pruebas) y
`test_keyring_at_startup.py::test_el_arranque_se_niega_con_una_clave_maestra_distinta`,
y las dos se verificaron **desactivando la comprobación** y viéndolas fallar.

Lo que sí comprobé en tu instancia: tu copia del llavero y la clave que usa el
servidor tienen la misma huella (`349fdbfb...`), y un reinicio normal no dispara
ninguna falsa alarma.

### 2.6 Lo que mi ejecución NO prueba

Esto corrió en **tu máquina de desarrollo**, con tu `.env` y Docker Desktop sobre
Windows. Cuando despliegues en el servidor real habrá otra arquitectura, otro
`.env` y otros permisos de fichero. El llavero en particular se comprueba por
permisos POSIX y por el dueño del fichero, y eso se comporta distinto fuera de
Windows.

---

## 3. Los comandos, por si quieres repetir alguno

Están en el apéndice, en PowerShell. No hace falta que los corras: están para que
puedas mirar por tu cuenta cualquier cosa que te haya reportado.

---

## 4. Apéndice A: preparación y token

Hay cuatro migraciones nuevas (`0007` a `0010`), así que **los dos servicios**:

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Al arrancar, el servidor **genera tu clave maestra** si no existe y te avisa en
el log de que la respaldes.

> **Ese aviso sale una sola vez**, en el arranque en que la clave se crea. Si no
> lo encuentras, lo normal es que ya estuviera creada: es el estado correcto, no
> un fallo. Para verlo si quieres, sin `--tail`, que lo recorta:

```powershell
docker compose logs api | Select-String -Pattern "PRIMER ARRANQUE"
```

Lo que sí conviene comprobar en cualquier arranque es que la clave existe y que
tu copia es **la misma** que usa el servidor. Esto imprime una huella, nunca la
clave:

```powershell
docker compose exec api sha256sum /keyring/secret.key
```

> **Esa clave importa de verdad.** No viaja en los backups a propósito, y sin
> ella no se pueden descifrar los secretos de instancia ni reaplicar la
> anonimización tras restaurar. Guárdala **por un canal distinto** de donde
> guardes los backups. Vive en el volumen `keyring`, fuera de `/data`.

Para sacarla del volumen y guardarla donde quieras (cambia la ruta de destino
por la tuya):

```powershell
docker compose cp api:/keyring/secret.key ./melora-clave-maestra.key
```

Y la misma huella sobre el fichero copiado, que tiene que coincidir con la de
arriba:

```powershell
Get-FileHash .\melora-clave-maestra.key -Algorithm SHA256 | Select-Object -ExpandProperty Hash
```

> Ese fichero **es** la clave. Muévelo a donde lo guardes de verdad y bórralo
> del disco de trabajo. El `.gitignore` ignora `*.key`, así que con ese nombre
> no se te cuela en un commit por accidente -- pero aun así no es sitio para
> dejarla.

Para leer la auditoría necesitas un token. Esto te lo deja en `$TOKEN` y te
pide la contraseña por teclado:

```powershell
$pass = Read-Host "Tu contraseña"
$body = @{ username = "joel"; password = $pass } | ConvertTo-Json
$login = Invoke-RestMethod -Uri "http://localhost:8000/api/v1/auth/login" -Method Post -ContentType "application/json" -Body $body
$TOKEN = $login.access_token
$cabeceras = @{ Authorization = "Bearer $TOKEN" }
$pass = $null
```

> La contraseña se pide con `Read-Host` y **no** se escribe en el comando a
> propósito: escrita en la línea queda en el historial de PowerShell, y es así
> como acaba pegada donde no toca.

Y la primera consulta:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/admin/audit?limit=10" -Headers $cabeceras | ConvertTo-Json -Depth 8
```

---

## 5. Apéndice B: los casos, con sus comandos

### M5b-A · El diario existe y tiene un principio

| Campo | Contenido |
|---|---|
| `Purpose` | Que la auditoría esté viva y que se vea **desde cuándo**. Un diario que empieza en blanco es indistinguible de uno al que le han borrado el principio; por eso, antes de la primera entrada, se escribe una que marca el comienzo. |

> **El diario empieza vacío, y eso es correcto.** La marca `audit.started` no se
> escribe al arrancar: se escribe en la **misma transacción que la primera
> entrada de verdad**, para que ninguna entrada pueda quedar registrada sin que
> su principio lo esté. Y entrar en la app no se audita (D-106 lo explica: hacerlo
> obligaría a escribir en el camino caliente del login). Así que si consultas
> antes de hacer nada, `items` sale **vacío**. No es un fallo.

1. Haz la consulta de arriba, antes de tocar nada.
   → `items` está vacío, o trae solo lo de pruebas anteriores. Apunta cuántas
   entradas hay.
2. Provoca **una** acción auditable. La más limpia es crear una cuenta de
   prueba:

```powershell
docker compose exec api melora create-user --username prueba-m5a --email prueba-m5a@example.test --role listener
```

3. Vuelve a consultar.
   → Ahora hay **dos** entradas nuevas: una con `"action": "audit.started"` y
   `"actor": {"kind": "system"}`, y otra con `"action": "users.create"`. La
   marca de inicio tiene que estar **antes** que la otra.
4. Repite el paso 2 con otro nombre y consulta otra vez.
   → Aparece una segunda `users.create`, pero **ninguna** `audit.started` más:
   se escribe una sola vez en la vida de la instancia.
5. Fíjate en que **no** hay una entrada de la creación de tu propio Owner.
   → **Correcto, y no se puede arreglar**: tu Owner se creó antes de que
   existiera la auditoría, y eso no se rellena hacia atrás. Está anotado como
   limitación conocida.

`Pass criteria`: la marca de inicio aparece con la primera entrada, no antes, y
no vuelve a aparecer nunca.

> Las cuentas de prueba se borran en M5b-F, o ya mismo con
> `docker compose exec api melora delete-user --username prueba-m5a`.

---

### M5b-B · Un evento de seguridad real queda registrado

| Campo | Contenido |
|---|---|
| `Purpose` | Que lo que se audita sea un hecho de verdad y no una entrada de adorno. Se provoca el caso que más importa: la reutilización de un *refresh token*, que es la señal de que alguien ha robado una credencial. |

1. Entra en la app con **"Remember this device"** marcado, y ciérrala.
2. Vuelve a abrirla y deja que entre sola. Eso **rota** la credencial: la
   anterior queda inservible.
3. Cierra sesión y vuelve a entrar con la casilla marcada otra vez.
4. Consulta la auditoría filtrando:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/admin/audit?action=auth.session.revoked&limit=5" -Headers $cabeceras | ConvertTo-Json -Depth 8
```

   → Salen tus revocaciones de sesión, con la fecha y el alcance.

`Pass criteria`: aparecen entradas reales de lo que acabas de hacer, no una
lista vacía.

---

### M5b-C · No puedes borrar el rastro. Ni tú. **← el caso que define M5b**

| Campo | Contenido |
|---|---|
| `Purpose` | La garantía entera del milestone. La auditoría es *append-only*: ni la aplicación ni el Owner pueden editarla ni borrarla. La única excepción es la caducidad por retención, y ésa tampoco se puede adelantar. |

> **Antes de empezar, asegúrate de que hay al menos una entrada** (haz M5b-A).
> Un `DELETE` sobre una tabla vacía no borra ninguna fila, así que no dispara
> ninguna guarda: devuelve `DELETE 0` y **parece que la protección no existe**.
> Comprobado ejecutándolo. Si el diario está vacío, este caso no prueba nada.

1. Intenta borrar una entrada a mano, con el rol que usa la aplicación:

```powershell
docker compose exec postgres psql -U melora_app -d melora -c "DELETE FROM audit_event;"
```

   → **Falla**, con uno de estos dos mensajes según qué entrada evalúe primero:

   - `audit_event es append-only: la marca de inicio del diario no se borra`
   - `audit_event es append-only: la entrada <id> no ha caducado segun la
     retencion (ADR-0006 13.5)`

   Los dos son correctos. El primero suele salir porque `audit.started` es la
   entrada más antigua, y desde la migración `0009` tiene su propia guarda: si
   se pudiera borrar, la siguiente entrada escribiría una marca de inicio nueva
   y el diario afirmaría haber empezado en una fecha falsa.

2. Intenta modificarla:

```powershell
docker compose exec postgres psql -U melora_app -d melora -c "UPDATE audit_event SET action = 'otra_cosa';"
```

   → **Falla**, con `permission denied for table audit_event`.

   No es el mensaje del disparador, y es a propósito: desde la migración `0009`
   la aplicación **no tiene** permiso de `UPDATE` sobre esa tabla, así que el
   rechazo llega una capa antes de llegar al disparador. Es la guarda más fuerte
   de las dos -- un disparador se puede desactivar teniendo privilegios; un
   privilegio que no se tiene no se puede ejercer.

3. Ahora el intento astuto: acortar la retención para que "caduque" lo reciente.
   La retención está en 730 días y el mínimo es 180.

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/admin/settings/audit-retention" -Method Put -Headers $cabeceras -ContentType "application/json" -Body '{"retention_days": 180}' | ConvertTo-Json
```

   → Te pide **reautenticarte** (`auth.reauth_required`). No es un error: una
   operación crítica exige la contraseña otra vez aunque tu sesión sea válida.

4. Reautentícate y repite:

```powershell
$pass = Read-Host "Tu contraseña"
$cuerpo = @{ password = $pass } | ConvertTo-Json
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/auth/reauth" -Method Post -Headers $cabeceras -ContentType "application/json" -Body $cuerpo | ConvertTo-Json
$pass = $null
```

   → Ahora el `PUT` del paso 3 funciona.
5. Vuelve a intentar el borrado del paso 1.
   → **Sigue fallando.** Las entradas ya escritas guardan la retención que había
   cuando nacieron, así que acortarla **no acorta su vida**. Eso es lo que
   impide usar el ajuste para tapar algo reciente.
6. Deja la retención como estaba:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/admin/settings/audit-retention" -Method Put -Headers $cabeceras -ContentType "application/json" -Body '{"retention_days": 730}' | ConvertTo-Json
```

`Pass criteria`: los tres intentos de borrar o alterar fallan, y el cambio de
retención queda él mismo registrado en la auditoría.

---

### M5b-D · Borrar una cuenta no borra lo que hizo

| Campo | Contenido |
|---|---|
| `Purpose` | Que nadie pueda borrar su cuenta para hacer desaparecer sus acciones. Al eliminar un usuario, sus datos personales se van y su rastro **se queda**, bajo un seudónimo estable. |

1. Crea una cuenta de prueba:

```powershell
docker compose exec api melora create-user --username prueba-m5b --email prueba@example.test --role listener
```

2. Entra con ella desde la app y cierra alguna sesión, para que genere rastro.
3. Bórrala:

```powershell
docker compose exec api melora delete-user --username prueba-m5b
```

   → Pide confirmación escribiendo el nombre. Al terminar imprime un
   **seudónimo** del tipo `deleted-user:…`.
4. Busca ese seudónimo en la auditoría:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/admin/audit?actor=deleted-user:PEGA_AQUI_EL_SEUDONIMO&limit=10" -Headers $cabeceras | ConvertTo-Json -Depth 8
```

   → Salen sus acciones, **sin su nombre, sin su correo y sin su identificador**.
   Se ve *qué* hizo y *cuándo*, no *quién* era.
5. Comprueba que el usuario ya no existe:

```powershell
docker compose exec postgres psql -U melora_app -d melora -c "SELECT username FROM app_user;"
```

`Pass criteria`: la cuenta desaparece, su rastro permanece anonimizado, y no hay
forma de pasar del seudónimo a la persona.

---

### M5b-E · La salida de emergencia

| Campo | Contenido |
|---|---|
| `Purpose` | Que, si pierdes el acceso, haya una salida **explícita y con rastro**. Hasta hoy la única era borrar tu fila a mano y reiniciar, que funciona y **no deja constancia de nada**. |

> **Esto cambia tu contraseña de verdad.** Hazlo cuando no te importe, y ten a
> mano la que vayas a poner.

1. Ejecútalo:

```powershell
docker compose exec api melora break-glass
```

   → Pide confirmación escribiendo tu nombre de usuario, y luego la contraseña
   nueva dos veces. Avisa de que la cambies en cuanto entres.
2. Comprueba que **todas tus sesiones se han cerrado**: la app te pedirá entrar
   de nuevo.
3. Entra con la contraseña nueva.
4. Vuelve a ejecutar `melora break-glass`.
   → **Se niega**, diciendo cuándo estará disponible otra vez. El derecho se
   consume **al entrar**, no al ejecutarlo: si te hubieras equivocado al teclear
   la contraseña, habrías podido repetirlo al momento (D-106).
5. Comprueba que quedó registrado:

```powershell
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/admin/audit?action=owner.break_glass&limit=5" -Headers $cabeceras | ConvertTo-Json -Depth 8
```

`Pass criteria`: entras con la contraseña nueva, las sesiones anteriores están
muertas, el segundo intento se niega, y hay una entrada de auditoría con actor
`system`.


### M5b-K · La clave maestra equivocada no arranca

| Campo | Contenido |
|---|---|
| **Qué se comprueba** | Que restaurar la base de datos con **otro** llavero se detecta, en vez de arrancar en silencio con los seudónimos roto |
| **Por qué** | Hallazgo SEC-F4 de la auditoría. El fallo cerrado cubría la clave que *falta*; una clave *distinta* pasaba, y con ella la anonimización acuña un seudónimo nuevo para la misma persona cada vez |

**Pasos**

1. Reinicia los servicios y comprueba que arrancan bien (es el caso normal:
   la clave es la misma):

```powershell
docker compose restart api; Start-Sleep 10; (Invoke-WebRequest -Uri "http://localhost:8000/healthz" -UseBasicParsing).StatusCode
```

2. Ahora simula el error del operador. **Guarda primero la clave buena** con el
   comando de la preparación, porque este paso la sustituye:

```powershell
docker compose exec api sh -c 'head -c 32 /dev/urandom | base64 > /keyring/secret.key && chmod 600 /keyring/secret.key'
```

3. Reinicia e intenta usarla:

```powershell
docker compose restart api; Start-Sleep 10; docker compose logs api --tail 20 | Select-String -Pattern "no es la que"
```

**Esperado**

- En el paso 1, `200`: la misma clave no molesta.
- En el paso 3, el api **no** queda sano y el log dice que la clave maestra no
  es la que produjo el estado guardado, nombrando D-91.

4. **Déjalo como estaba**: devuelve la clave que guardaste y reinicia.

```powershell
docker compose cp .\melora-clave-maestra.key api:/keyring/secret.key; docker compose exec api chmod 600 /keyring/secret.key; docker compose restart api
```

> Si te quedas sin la clave buena, la instancia no arranca y hay que borrar la
> fila de `keyring_check` como propietario. Por eso el paso 2 avisa antes.
> **Si no te apetece tocar esto, sáltate el caso M5b-K entero**: lo cubren
> `tests/integration/test_keyring_check.py` y
> `test_keyring_at_startup.py::test_el_arranque_se_niega_con_una_clave_maestra_distinta`,
> que sí se ejecutaron.
