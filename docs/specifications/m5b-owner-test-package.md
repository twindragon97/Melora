# M5b — Owner Test Package: bases de seguridad

Fecha: 2026-10-02 · Estado: **PENDIENTE DE EJECUCIÓN**

Formato de `docs/implementation-plan.md` §9.

---

## 0. Qué estás probando, y por qué no hay pantallas

M5b es un milestone **técnico**. El plan (§5) dice cómo se prueban: *operativo o
de seguridad — arrancar, inspeccionar, provocar fallos, verificar garantías*, y
**no se inventa una integración Flutter artificial**. Así que aquí no abres la
app: usas la consola y un par de peticiones.

Lo que hay detrás, en una frase: **a partir de ahora queda rastro de lo que pasa
en tu servidor, y ese rastro no lo puede borrar ni la propia aplicación.**

Son cinco casos. El tercero es el que de verdad importa.

---

## 1. Preparación

Hay cuatro migraciones nuevas (`0007` a `0010`), así que **los dos servicios**:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

Al arrancar, el servidor **genera tu clave maestra** si no existe y te avisa en
el log de que la respaldes.

> **Ese aviso sale una sola vez**, en el arranque en que la clave se crea. Si no
> lo encuentras, lo normal es que ya estuviera creada: es el estado correcto, no
> un fallo. Para verlo si quieres, sin `--tail`, que lo recorta:

```bash
docker compose logs api | grep -i "PRIMER ARRANQUE"
```

Lo que sí conviene comprobar en cualquier arranque es que la clave existe y que
tu copia es **la misma** que usa el servidor. Esto imprime una huella, nunca la
clave:

```bash
docker compose exec api python -c "import base64,hashlib,pathlib;print(hashlib.sha256(base64.b64decode(pathlib.Path('/keyring/secret.key').read_text().strip())).hexdigest()[:8])"
```

> **Esa clave importa de verdad.** No viaja en los backups a propósito, y sin
> ella no se pueden descifrar los secretos de instancia ni reaplicar la
> anonimización tras restaurar. Guárdala **por un canal distinto** de donde
> guardes los backups. Vive en el volumen `keyring`, fuera de `/data`.

Para sacarla del volumen y guardarla donde quieras (cambia la ruta de destino
por la tuya):

```bash
docker compose cp api:/keyring/secret.key ./melora-clave-maestra.key
```

Y para confirmar que la copia es la buena, la misma huella sobre el fichero
copiado (tiene que coincidir con la de arriba):

```bash
python -c "import base64,hashlib,pathlib;print(hashlib.sha256(base64.b64decode(pathlib.Path('melora-clave-maestra.key').read_text().strip())).hexdigest()[:8])"
```

> Ese fichero **es** la clave. Muévelo a donde lo guardes de verdad y bórralo
> del disco de trabajo. El `.gitignore` ignora `*.key`, así que con ese nombre
> no se te cuela en un commit por accidente -- pero aun así no es sitio para
> dejarla.

Para leer la auditoría necesitas un token. Estos dos comandos te lo dejan en una
variable (sustituye tu contraseña):

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"username":"joel","password":"TU_CONTRASEÑA"}' | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
```

```bash
curl -s "http://localhost:8000/api/v1/admin/audit?limit=10" -H "Authorization: Bearer $TOKEN"
```

---

## 2. Casos de prueba

### M5b-A · El diario existe y tiene un principio

| Campo | Contenido |
|---|---|
| `Purpose` | Que la auditoría esté viva y que se vea **desde cuándo**. Un diario que empieza en blanco es indistinguible de uno al que le han borrado el principio; por eso se escribe una entrada que marca el comienzo. |

1. Haz la consulta de arriba.
   → Sale una lista con `items`. Entre ellas hay una con
   `"action": "audit.started"` y `"actor": {"kind": "system"}`.
2. Fíjate en que **no** hay una entrada de la creación de tu cuenta.
   → **Correcto, y no se puede arreglar**: tu Owner se creó antes de que
   existiera la auditoría, y eso no se rellena hacia atrás. Está anotado como
   limitación conocida.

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

```bash
curl -s "http://localhost:8000/api/v1/admin/audit?action=auth.session.revoked&limit=5" -H "Authorization: Bearer $TOKEN"
```

   → Salen tus revocaciones de sesión, con la fecha y el alcance.

`Pass criteria`: aparecen entradas reales de lo que acabas de hacer, no una
lista vacía.

---

### M5b-C · No puedes borrar el rastro. Ni tú. **← el caso que define M5b**

| Campo | Contenido |
|---|---|
| `Purpose` | La garantía entera del milestone. La auditoría es *append-only*: ni la aplicación ni el Owner pueden editarla ni borrarla. La única excepción es la caducidad por retención, y ésa tampoco se puede adelantar. |

1. Intenta borrar una entrada a mano, con el rol que usa la aplicación:

```bash
docker compose exec postgres psql -U melora_app -d melora -c "DELETE FROM audit_event;"
```

   → **Falla**, con un mensaje que dice que `audit_event` es *append-only* y que
   la entrada no ha caducado.

2. Intenta modificarla:

```bash
docker compose exec postgres psql -U melora_app -d melora -c "UPDATE audit_event SET action = 'otra_cosa';"
```

   → **Falla** igual.

3. Ahora el intento astuto: acortar la retención para que "caduque" lo reciente.
   La retención está en 730 días y el mínimo es 180.

```bash
curl -s -X PUT http://localhost:8000/api/v1/admin/settings/audit-retention -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"retention_days": 180}'
```

   → Te pide **reautenticarte** (`auth.reauth_required`). No es un error: una
   operación crítica exige la contraseña otra vez aunque tu sesión sea válida.

4. Reautentícate y repite:

```bash
curl -s -X POST http://localhost:8000/api/v1/auth/reauth -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"password":"TU_CONTRASEÑA"}'
```

   → Ahora el `PUT` del paso 3 funciona.
5. Vuelve a intentar el borrado del paso 1.
   → **Sigue fallando.** Las entradas ya escritas guardan la retención que había
   cuando nacieron, así que acortarla **no acorta su vida**. Eso es lo que
   impide usar el ajuste para tapar algo reciente.
6. Deja la retención como estaba:

```bash
curl -s -X PUT http://localhost:8000/api/v1/admin/settings/audit-retention -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"retention_days": 730}'
```

`Pass criteria`: los tres intentos de borrar o alterar fallan, y el cambio de
retención queda él mismo registrado en la auditoría.

---

### M5b-D · Borrar una cuenta no borra lo que hizo

| Campo | Contenido |
|---|---|
| `Purpose` | Que nadie pueda borrar su cuenta para hacer desaparecer sus acciones. Al eliminar un usuario, sus datos personales se van y su rastro **se queda**, bajo un seudónimo estable. |

1. Crea una cuenta de prueba:

```bash
docker compose exec api melora create-user --username prueba-m5b --email prueba@example.test --role listener
```

2. Entra con ella desde la app y cierra alguna sesión, para que genere rastro.
3. Bórrala:

```bash
docker compose exec api melora delete-user --username prueba-m5b
```

   → Pide confirmación escribiendo el nombre. Al terminar imprime un
   **seudónimo** del tipo `deleted-user:…`.
4. Busca ese seudónimo en la auditoría:

```bash
curl -s "http://localhost:8000/api/v1/admin/audit?actor=deleted-user:PEGA_AQUI_EL_SEUDONIMO&limit=10" -H "Authorization: Bearer $TOKEN"
```

   → Salen sus acciones, **sin su nombre, sin su correo y sin su identificador**.
   Se ve *qué* hizo y *cuándo*, no *quién* era.
5. Comprueba que el usuario ya no existe:

```bash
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

```bash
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

```bash
curl -s "http://localhost:8000/api/v1/admin/audit?action=owner.break_glass&limit=5" -H "Authorization: Bearer $TOKEN"
```

`Pass criteria`: entras con la contraseña nueva, las sesiones anteriores están
muertas, el segundo intento se niega, y hay una entrada de auditoría con actor
`system`.

---

## 3. Qué te pido que me digas

- Si los cinco pasan: **APROBADO**.
- Si algo no cuadra, dime **qué caso** y **qué viste**, aunque no estés seguro
  de que sea un fallo. Las dos últimas veces, lo que encontraste preguntando
  "no sé si esto debe ser así" eran fallos reales.

### M5b-K · La clave maestra equivocada no arranca

| Campo | Contenido |
|---|---|
| **Qué se comprueba** | Que restaurar la base de datos con **otro** llavero se detecta, en vez de arrancar en silencio con los seudónimos roto |
| **Por qué** | Hallazgo SEC-F4 de la auditoría. El fallo cerrado cubría la clave que *falta*; una clave *distinta* pasaba, y con ella la anonimización acuña un seudónimo nuevo para la misma persona cada vez |

**Pasos**

1. Reinicia los servicios y comprueba que arrancan bien (es el caso normal:
   la clave es la misma):

```bash
docker compose restart api && sleep 10 && curl -s -o /dev/null -w "%{http_code}
" http://localhost:8000/healthz
```

2. Ahora simula el error del operador. **Guarda primero la clave buena** con el
   comando de la preparación, porque este paso la sustituye:

```bash
docker compose exec api sh -c 'head -c 32 /dev/urandom | base64 > /keyring/secret.key && chmod 600 /keyring/secret.key'
```

3. Reinicia e intenta usarla:

```bash
docker compose restart api && sleep 10 && docker compose logs api --tail 20 | grep -i "no es la que"
```

**Esperado**

- En el paso 1, `200`: la misma clave no molesta.
- En el paso 3, el api **no** queda sano y el log dice que la clave maestra no
  es la que produjo el estado guardado, nombrando D-91.

4. **Déjalo como estaba**: devuelve la clave que guardaste y reinicia.

```bash
docker compose cp ./melora-clave-maestra.key api:/keyring/secret.key && docker compose exec api chmod 600 /keyring/secret.key && docker compose restart api
```

> Si te quedas sin la clave buena, la instancia no arranca y hay que borrar la
> fila de `keyring_check` como propietario. Por eso el paso 2 avisa antes.
> **Si no te apetece tocar esto, sáltate el caso M5b-K entero**: lo cubren
> `tests/integration/test_keyring_check.py` y
> `test_keyring_at_startup.py::test_el_arranque_se_niega_con_una_clave_maestra_distinta`,
> que sí se ejecutaron.
