# M2 — Handshake: especificación operativa

Milestone **M2** de `docs/implementation-plan.md` §6: la primera vertical slice
real. Deriva de **ADR-0011 §1, §2, §5 y §6** y de **ADR-0006 §11**; no decide
nada que esos ADR ya decidan, solo fija los valores concretos y el reparto de
trabajo.

Estado: **en implementación** (2026-09-24).

---

## 1. Qué es M2

Que MeloraClient deje de fingir que habla con un servidor y hable de verdad con
uno, por un solo endpoint: el handshake público.

Hoy `SessionController._resolveDemoPhase` decide el resultado mirando si la URL
contiene `unreachable` u `old`. Ese es el andamiaje que M2 retira. La máquina de
estados aprobada en M0 —`disconnected · checking · serverOk · authRequired ·
serverError · incompatible`— **no cambia**: cambia quién la resuelve.

**Dentro:** el endpoint, su contrato completo, la capa HTTP del cliente, la
pantalla de conexión funcionando contra un servidor real, la pantalla
bloqueante de "actualiza el cliente", y las pruebas de las dos partes más una
de integración real entre ambas.

**Fuera, y no es un fallo:** login, tokens, sesiones, usuarios, `/me/bootstrap`,
catálogo. M3 en adelante.

---

## 2. El endpoint

`GET /api/v1/server` — público (ADR-0011 §6, lista cerrada; ya está en
`public_endpoints.py`, así que AT-4 lo acepta sin declarar capacidad).

### 2.1 Cuerpo de la respuesta

```json
{
  "product_id": "melora",
  "api_version": "v1",
  "minimum_client_version": "0.1.0",
  "server_name": "El servidor de Joel",
  "authentication_required": true,
  "server_features": []
}
```

| Campo | Origen | Notas |
|---|---|---|
| `product_id` | constante `"melora"` | Es lo que permite a un cliente distinguir un servidor Melora de cualquier otra cosa que responda 200 en esa ruta. No es configurable: si fuera configurable no serviría para identificar nada. |
| `api_version` | constante `"v1"` | La mayor que habla hoy el servidor, con la misma forma que el segmento de ruta, para que el cliente componga la base sin traducir. |
| `minimum_client_version` | `MELORA_MINIMUM_CLIENT_VERSION`, por defecto `0.1.0` | SemVer completa (D-77). Configurable porque quien decide qué clientes acepta su instancia es el operador. |
| `server_name` | `MELORA_SERVER_NAME`, opcional | Si no está configurada, **el campo se omite** del JSON; no se envía `null` ni cadena vacía. Es un campo opcional del contrato, no un campo obligatorio sin valor. |
| `authentication_required` | constante `true` | D-25. Es `true` en toda la v1. |
| `server_features` | lista, **vacía en M2** | Ni `invitations.preview` ni `lastfm.callback` existen todavía. Vacía significa "nada opcional anunciado", no error (ADR-0011 §5, regla 3). Se llena cuando cada función exista, en su milestone. |

`supported_api_versions[]` **no se implementa**: ADR-0011 §5 lo reserva para
cuando exista una segunda mayor, y no existe.

**Prohibido:** cualquier estadística, recuento, dato de catálogo o señal de
actividad (D-23). La superficie pública no revela contenido ni uso.

### 2.2 Cabeceras

De respuesta, en toda respuesta del servidor y no solo en esta ruta:

- `X-Request-Id` — siempre. **Lo genera el servidor**, nunca el que llama: si
  el cliente lo eligiera, podría repetir el mismo valor en miles de peticiones
  distintas y el log dejaría de atribuir unívocamente (revisión de seguridad
  de M2, A5). Si viene un `X-Request-Id` entrante aceptable, se registra
  aparte en el log como `client_request_id`, pero nunca sustituye al generado
  por el servidor. Es lo que correlaciona un `problem+json` con la línea del
  log.
- `Cache-Control: private` por defecto.
- `RateLimit-Limit`, `RateLimit-Remaining`, `RateLimit-Reset` en las rutas
  limitadas.
- `Retry-After` en `429` y `503`.

De petición:

- `X-Melora-Client: melora-flutter/<semver> (<plataforma>)` — **obligatoria y
  tolerante**: si falta o no se puede interpretar, la petición se atiende, se
  registra como cliente desconocido y **no obtiene ninguna concesión de
  compatibilidad** (ADR-0011 §1).

### 2.3 Límite de peticiones

60/min por IP (ADR-0011 §6). Al superarlo: `429` con `problem+json`,
`code: rate_limited` y `Retry-After`.

Es un contador en memoria del proceso. No hay varias instancias de `api`, así
que un almacén compartido sería complejidad sin problema que resolver; cuando
la haya, cambia la implementación y no el contrato. **Queda anotado en las
limitaciones conocidas**, no escondido.

La IP del cliente se toma de la conexión. **No** se lee `X-Forwarded-For`
todavía: detrás de un proxy inverso mal configurado, confiar en esa cabecera
permite a cualquiera falsear su IP y saltarse el límite. Cuando M26 documente
el despliegue tras proxy, se decide allí y con configuración explícita.

### 2.4 Errores

`application/problem+json` (RFC 9457) en toda respuesta ≥ 400, con la forma de
ADR-0011 §2. **`code` es el contrato**, `detail` es texto neutro de
diagnóstico. Nunca secretos en ningún campo.

Códigos que M2 puede emitir: `rate_limited` (429), `client.too_old` (426),
`api.version_unsupported` (404), `validation_error` (422). El `422` es el que
produce FastAPI para un error de validación de petición y ADR-0011 §2 lo
admite igual que el `400` (`400` validación, `422` semántica); el código no
cambia, era esta especificación la que decía `400` de más.

### 2.5 Puerta de versión de cliente

Un cliente por debajo de `minimum_client_version` recibe **`426 Upgrade
Required`** con `code: client.too_old`, y la versión mínima en el cuerpo, en
**todo salvo el handshake y el liveness** (ADR-0011 §5).

Esas dos exenciones son la razón de que la puerta funcione: un cliente
demasiado antiguo tiene que poder leer el handshake para enterarse de por qué
lo rechazan. Si la puerta cubriera el handshake, el cliente solo vería un error
sin explicación.

En M2 no hay ninguna otra ruta que la puerta pueda rechazar. Se implementa
igualmente, porque negociar la versión **es** lo que M2 entrega, y se prueba
con una ruta de prueba montada solo en los tests: fingir que está implementada
y comprobarla en M3 sería exactamente el tipo de comprobación decorativa que
este proyecto ya ha pagado dos veces.

---

## 3. El cliente

### 3.1 Capa HTTP

Dependencia nueva: la decide **ADR-0016**, que se escribe antes de tocar código
de cliente (`.claude/rules/architecture.md` obliga a registrar una dependencia
nueva en un ADR).

Requisitos que esa capa debe cumplir, vengan de donde vengan:

- Tiempo de espera explícito y corto en el handshake: el usuario está mirando
  una pantalla de "conectando" y un servidor que no responde debe fallar en
  segundos, no en el timeout por defecto del sistema.
- `X-Melora-Client` en **todas** las peticiones, compuesta una sola vez a
  partir de la versión de `pubspec.yaml` y la plataforma.
- Lectura de `problem+json`: el cliente decide la UI por `code`, nunca por
  `detail`, y **localiza** el texto (ADR-0011 §2).
- Tolerancia a campos y valores desconocidos (ADR-0011 §1 y §5, regla 1): un
  campo que el cliente no entiende se ignora, no rompe el parseo.
- Sin lógica de negocio: traduce HTTP a resultados de dominio y nada más.

### 3.2 De la respuesta a la máquina de estados aprobada

| Situación | Fase resultante |
|---|---|
| 200, `product_id == "melora"`, versión del cliente ≥ `minimum_client_version` | `authRequired` (porque `authentication_required` es `true`) |
| 200 pero `product_id` distinto, o el cuerpo no es un handshake | `serverError` — hay algo ahí, pero no es Melora |
| 200 y versión del cliente < `minimum_client_version` | `incompatible` |
| `api_version` que el cliente no soporta | `incompatible` |
| 426 `client.too_old` | `incompatible` |
| No resuelve, no conecta, TLS inválido, timeout, 5xx | `serverError` |
| 429 | `serverError`, con el texto de "inténtalo en un momento" |

`serverOk` queda para cuando el servidor conteste y todavía no se sepa si hace
falta autenticarse; con `authentication_required` fijo a `true` en v1, el
camino normal pasa directo a `authRequired`.

### 3.3 Lo que hay que retirar

- `SessionController._resolveDemoPhase` y las URL mágicas `unreachable` / `old`.
- El uso de `mock_users.currentServerInfo.url` como valor inicial del campo.
- El panel **`M0 demo states`** para lo que respecta a la conexión: ADR-0015 lo
  registró como andamiaje que **debe retirarse cuando exista backend real**, y
  para el handshake ese momento es este. El resto del panel, que simula estados
  de pantallas sin backend, sigue vivo hasta su milestone.

---

## 4. Orden de trabajo

1. **Deuda de M0 vencida** (`m0-visual-rework.md` §7, F7): los 55 literales de
   color de `features/shell/desktop_shell.dart` y el tamaño de ese fichero. Se
   acordó pagarla "antes de escribir código de M1"; M1 resultó ser solo
   servidor, así que vence ahora, que es cuando se vuelve a tocar código de
   cliente.
2. **ADR-0016** — capa de red de MeloraClient.
3. **Servidor** — endpoint, cabeceras, límite, `problem+json`, puerta de
   versión, y sus pruebas.
4. **Cliente** — capa HTTP, handshake, pantalla de conexión real, pantalla
   bloqueante de actualización, y sus pruebas.
5. **Integración real** cliente↔servidor.
6. Code review · revisión de seguridad (superficie pública nueva) · OWNER TEST
   PACKAGE partido en dos: lo que ejecuto yo y lo que juzga el owner.

El paso 3 no depende de los pasos 1 y 2, así que empieza en paralelo a ellos.

---

## 5. Limitaciones conocidas que M2 va a dejar

1. El límite de peticiones vive en la memoria del proceso: reiniciar `api` lo
   reinicia, y no serviría para varias instancias.
2. No se interpreta `X-Forwarded-For`, así que detrás de un proxy inverso el
   límite contará la IP del proxy, no la del cliente. Decisión deliberada
   (§2.3); se resuelve al documentar el despliegue tras proxy.
3. `server_features[]` va vacía. Es correcto hoy y deja de serlo en cuanto
   exista la primera función opcional.
