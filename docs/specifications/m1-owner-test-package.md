# M1 — OWNER TEST PACKAGE

Fecha: 2026-09-23 · `M1.status` = `READY_FOR_OWNER_TEST` · `owner_approval` = `PENDING`

Formato de `docs/implementation-plan.md` §9 y §10. Los siete puntos que prueba
el owner salen de §7 del mismo documento.

---

## A. Summary

M1 es el **cimiento técnico** de MeloraServer. No es una funcionalidad: es lo
que permite que las siguientes existan.

Qué se implementó:

- Proyecto Python con el stack ya decidido en los ADR: FastAPI confinado a
  `interfaces/http/`, Uvicorn, SQLAlchemy 2 asíncrono sobre asyncpg, Alembic y
  `uv` con lockfile.
- **`melora api`**: fase de preparación **sin socket** que aplica las
  migraciones como `melora_owner` bajo el advisory lock de la clave 1, descarta
  esas credenciales y solo entonces lanza Uvicorn, que sirve como `melora_app`.
- **`melora worker`**: comprueba la versión de esquema y se niega a arrancar si
  no la reconoce; si coincide, late en estado ocioso (M1 no tiene cola).
- **`GET /healthz`**: `200` sin cuerpo. Es la única ruta.
- **Pruebas de arquitectura AT-1 a AT-4**: rompen la build si FastAPI se escapa
  de `interfaces/http/`, si el worker importa el framework web, o si una ruta no
  declara el permiso que exige y tampoco está en la lista cerrada de endpoints
  públicos.
- **Tres roles de PostgreSQL separados de verdad**: cada proceso recibe solo la
  contraseña del rol que le toca usar.
- `Dockerfile` de dos imágenes y `docker-compose.yml` de tres servicios.

Qué **no** entra, y no es un fallo: autenticación, handshake, usuarios,
catálogo, búsqueda, descargas y cualquier módulo de dominio. Cada cosa llega en
su milestone.

---

## B. Environment

Todo esto se ejecuta **en tu servidor**, que es donde hay Docker.

1. Copia el repositorio (o solo `MeloraServer/`) a la máquina.
2. Crea un fichero `.env` **junto a `docker-compose.yml`**, con estas variables.
   Los nombres de rol pueden quedarse como están; las cuatro contraseñas las
   eliges tú y no deben salir de ese fichero:

   ```
   MELORA_DB_NAME=melora
   MELORA_DB_OWNER_USER=melora_owner
   MELORA_DB_APP_USER=melora_app
   MELORA_DB_WORKER_USER=melora_worker
   MELORA_DB_OWNER_PASSWORD=...
   MELORA_DB_APP_PASSWORD=...
   MELORA_DB_WORKER_PASSWORD=...
   MELORA_DB_SUPERUSER_USER=postgres
   MELORA_DB_SUPERUSER_PASSWORD=...
   MELORA_API_PUBLISHED_PORT=8000
   ```

   **`.env` no se versiona.** Si ese puerto 8000 ya lo usa algo en el servidor,
   cambia `MELORA_API_PUBLISHED_PORT`.

3. Levanta el stack desde `MeloraServer/`:

   ```bash
   docker compose up -d --build
   ```

El Postgres del compose vive dentro de su propio contenedor y **no publica
puerto**, así que no choca con el PostgreSQL que ya tienes en la máquina.

> **Estado (2026-09-23):** el stack se levantó y se recorrieron los siete casos
> en la máquina de desarrollo, con Docker ya instalado. Los tres fallos que
> aparecieron en el primer `up` —el punto de montaje del init de desarrollo, el
> entorno de Python construido en una ruta distinta a la definitiva y las
> variables de psql dentro de un bloque `$$`— están corregidos. Tu ejecución
> en el servidor sigue siendo el gate: es otra máquina, otra arquitectura
> posible y otro `.env`.
>
> **Estado (2026-09-24):** la revisión de código y una segunda revisión de
> seguridad encontraron veintiuna cosas entre las dos; están todas corregidas
> o registradas como deuda conocida, con el detalle en
> `docs/quality/milestones.md`. Las que cambian el comportamiento del servidor
> son cuatro: AT-4 —la comprobación que impide registrar una ruta sin declarar
> el permiso que exige— tenía cuatro puntos ciegos y ya no los tiene; el
> proceso `worker` cargaba Uvicorn sin necesitarlo; el descarte de la
> contraseña de `melora_owner` se deshacía solo al releer la configuración; y
> el `repr` de la configuración imprimía las contraseñas en claro. La batería
> pasó de 16 a 31 pruebas, sin omisiones en ningún orden de ejecución. El
> stack se volvió a levantar entero después de un reinicio de la máquina y se
> recuperó solo, sin intervención.

---

## C/D. Manual Test Cases y Expected Results

### TEST M1-01 — El stack arranca

**Purpose:** comprobar que los tres servicios se levantan y se ven entre sí.
**Preconditions:** `.env` creado, ningún contenedor de Melora en marcha.

**Steps:**
1. `docker compose up -d --build`
2. `docker compose ps`

**Expected:**
1. La construcción termina sin error y arranca los tres servicios.
2. Aparecen `postgres`, `api` y `worker`. `postgres` y `api` en `healthy`;
   `worker` en `running` (no tiene sonda todavía, y está documentado).

**Pass criteria:** los tres contenedores en marcha y ninguno reiniciándose en
bucle.
**Failure evidence:** `docker compose ps` y `docker compose logs`.

---

### TEST M1-02 — La API responde

**Purpose:** la única ruta pública de M1 contesta.
**Preconditions:** M1-01 superado.

**Steps:**
1. `curl -i http://localhost:8000/healthz` (o el puerto que hayas publicado).

**Expected:**
1. `HTTP/1.1 200 OK` y **sin cuerpo** (`content-length: 0`).

**Pass criteria:** 200 y cuerpo vacío.
**Failure evidence:** la salida de `curl -i` y `docker compose logs api`.

---

### TEST M1-03 — PostgreSQL correcto

**Purpose:** la base existe, con su esquema y sus extensiones.
**Preconditions:** M1-01 superado.

**Steps:**
1. `docker compose exec postgres psql -U postgres -d melora -c "\dx"`
2. `docker compose exec postgres psql -U postgres -d melora -c "select * from alembic_version"`
3. `docker compose exec postgres psql -U postgres -c "\du"`

**Expected:**
1. Aparecen `pg_trgm` y `unaccent`.
2. Una sola fila, con la revisión `0001_initial_extensions`.
3. Existen los tres roles: `melora_owner`, `melora_app` y `melora_worker`.

**Pass criteria:** las tres cosas.
**Failure evidence:** la salida de cada consulta.

---

### TEST M1-04 — Migraciones idempotentes

**Purpose:** volver a aplicarlas no cambia nada. Es lo que hace seguro reiniciar.
**Preconditions:** M1-03 superado.

**Steps:**
1. `docker compose restart api`
2. `docker compose logs --since 2m api`
3. Repite la consulta de `alembic_version` y `\dx` de M1-03.

**Expected:**
1. El contenedor reinicia.
2. En los logs **no** aparece ninguna línea `Running upgrade`: no había nada que
   aplicar.
3. La revisión y la lista de extensiones son **idénticas** a las de M1-03.

**Pass criteria:** sin migraciones nuevas y sin cambios en el esquema.
**Failure evidence:** los logs de `api` y las dos salidas de psql.

---

### TEST M1-05 — Reinicio completo

**Purpose:** tras reiniciar, el servicio vuelve solo, sin intervención y sin
perder el esquema.
**Preconditions:** M1-04 superado.

**Steps:**
1. `docker compose restart`
2. Espera a que `docker compose ps` muestre `api` en `healthy`.
3. `curl -i http://localhost:8000/healthz`

**Expected:**
1. Los tres servicios reinician.
2. `api` vuelve a `healthy` sin que tengas que tocar nada.
3. `200` otra vez.

**Pass criteria:** vuelve solo y responde.
**Failure evidence:** `docker compose ps` y los logs de `api`.

---

### TEST M1-06 — Postgres caído: fallo cerrado y recuperación

**Purpose:** sin base de datos, la API **no** sirve a medias; y cuando la base
vuelve, se recupera sola. Es la diferencia entre fallar y fallar en silencio.
**Preconditions:** M1-05 superado.

**Steps:**
1. `docker compose stop postgres`
2. `docker compose restart api`
3. `docker compose ps` y `docker compose logs --since 2m api`
4. `curl -i http://localhost:8000/healthz`
5. `docker compose start postgres`
6. Espera unos segundos y repite `curl -i http://localhost:8000/healthz`

**Expected:**
1. `postgres` se detiene.
2. `api` intenta arrancar.
3. `api` **no** queda `healthy`; en los logs aparece que PostgreSQL no está
   disponible y el proceso termina con código distinto de cero (Docker lo
   reinicia y vuelve a intentarlo: es correcto).
4. La conexión **se rechaza**. No debe haber ningún `200`, ni una API a medias,
   ni un `500`: el puerto no llega a abrirse.
5. `postgres` vuelve.
6. `api` acaba respondiendo `200` sin que tengas que tocar nada más.

**Pass criteria:** sin base no hay puerto abierto; con base vuelve solo.
**Failure evidence:** los logs de `api` del paso 3 y la salida de los dos `curl`.

---

### TEST M1-07 — La prueba de fronteras falla cuando debe

**Purpose:** comprobar que la batería de arquitectura no es decorativa. Es la
que impide que FastAPI se filtre al dominio y la que sostiene D-05.
**Preconditions:** tener el repositorio y Python en la máquina donde lo pruebes
(puede ser tu PC, no hace falta el servidor).

**Steps:**
1. Desde `MeloraServer/`: `.venv/Scripts/python.exe -m pytest tests -q`
2. Abre `src/melora/worker/main.py` y añade `import fastapi` **justo debajo de
   la línea `from __future__ import annotations`**. No lo pongas en la primera
   línea del fichero: Python exige que `from __future__` sea lo primero, y lo
   que obtendrías es un `SyntaxError` al recolectar las pruebas —un fallo real,
   pero no el que este caso quiere demostrar.
3. Vuelve a ejecutar `pytest tests -q`.
4. **Deshaz ese cambio** y ejecuta `pytest tests -q` una vez más.

**Expected:**
1. Todo en verde (31 pruebas).
2. —
3. **Falla**, señalando `worker/main.py` como violación del confinamiento
   (AT-1 y AT-2).
4. Vuelve a estar todo en verde.

**Pass criteria:** la prueba detecta la violación y deja de fallar al deshacerla.
**Failure evidence:** la salida de `pytest` de los pasos 3 y 4.

---

## E. Critical Regression

Ninguna: M1 es el primer milestone de servidor y no hay funcionalidad anterior
que pueda romper. **MeloraClient no se ha tocado** — sigue siendo el M0 que
aprobaste, con datos simulados y sin hablar con ningún servidor.

---

## F. Logs / Diagnostics

| Qué | Dónde |
|---|---|
| Arranque y migraciones de la API | `docker compose logs api` |
| Latido del worker y chequeo de esquema | `docker compose logs worker` |
| Estado de la base | `docker compose exec postgres psql -U postgres -d melora` |
| Estado de los contenedores | `docker compose ps` |

Si algo falla, copia el log completo del servicio afectado **desde el arranque**,
no solo la última línea: la causa suele estar en la fase de preparación.

---

## G. Known Issues

1. **El stack solo se ha probado en la máquina de desarrollo** (Windows con
   Docker Desktop, contenedores Linux/amd64). En tu servidor puede aparecer
   algo propio de esa plataforma; si el primer `up` falla, manda el log.
2. **El worker no tiene `HEALTHCHECK`.** M1 no expone todavía un latido que se
   pueda consultar desde fuera del proceso; aparece como `running`, no como
   `healthy`. Se añade cuando exista la cola de jobs.
3. **AT-5 no existe todavía.** La prueba de "un caso de uso por módulo sin
   cliente HTTP" no tiene nada que ejercitar mientras no haya módulos de
   dominio. Queda anotada, no falseada.

---

## H. Approval Request

**Ejecución delegada (2026-09-24).** El owner pidió expresamente que estos
siete casos los ejecutara yo, y que su participación quede reservada para las
pruebas de funcionamiento entre cliente y servidor. Los siete se recorrieron
enteros en la máquina de desarrollo, partiendo de un stack **destruido con sus
volúmenes** (`down -v`), que es la situación de un despliegue nuevo:

| Caso | Resultado |
|---|---|
| M1-01 | Los tres servicios arriba, ninguno reiniciándose en bucle |
| M1-02 | `HTTP/1.1 200 OK`, `content-length: 0` |
| M1-03 | `pg_trgm` y `unaccent`, revisión `0001_initial_extensions`, los tres roles |
| M1-04 | Cero `Running upgrade` tras reiniciar; la única ocurrencia es la del primer arranque, comprobada por marca de tiempo |
| M1-05 | Reinicio completo: vuelve solo y responde |
| M1-06 | Sin base, el puerto no sirve nada (`codigo=000`); al volver la base, `200` en ~10 s sin tocar nada |
| M1-07 | Con `import fastapi` en el worker fallan AT-1 y AT-2; deshecho, 31 en verde |

**Lo que esto no prueba:** es Windows con Docker Desktop y contenedores
linux/amd64, con mi `.env`. Tu servidor es otra máquina, posiblemente otra
arquitectura. Si el primer `up` allí falla, el log dirá por qué; el resto del
comportamiento ya está demostrado.

No avanzaré al siguiente milestone hasta que respondas **APROBADO**.
