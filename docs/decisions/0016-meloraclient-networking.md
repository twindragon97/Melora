# ADR-0016: Capa de red de MeloraClient

- Status: **Proposed**
- Date: 2026-09-24
- Milestone que lo motiva: **M2** (handshake, `docs/implementation-plan.md` §6). Se propone
  conforme a **D-62** ("si aparece otro tema que necesite ADR propio, se propone el siguiente
  número").
- Especificación operativa derivada: **`docs/specifications/m2-handshake.md`** §3.

## Context

ADR-0015 fijó estado, enrutado, shell y fronteras de MeloraClient, pero **no la red**: M0 no
hablaba con ningún servidor. M2 es el primer milestone en que el cliente hace una petición real,
así que hay que decidir con qué, y `.claude/rules/architecture.md` obliga a registrar una
dependencia nueva en un ADR antes de introducirla.

Hoy `MeloraClient/pubspec.yaml` solo depende de `flutter_riverpod` y `go_router`. La decisión no
es solo "qué paquete": es **qué tiene que resolver esta capa a lo largo del roadmap**, porque
elegir para el único `GET` de M2 y rehacerlo en M4 es la forma cara de decidirlo.

Lo que el contrato y el roadmap ya exigen de esta capa, y las fechas en que lo exigen:

- **M2** — un `GET` público, tiempo de espera corto y explícito, cabecera `X-Melora-Client`
  obligatoria en toda petición, lectura de `application/problem+json` (ADR-0011 §2) y tolerancia a
  campos y valores desconocidos (ADR-0011 §1 y §5).
- **M3/M4** — `Authorization: Bearer` en cada petición y, sobre todo, **rotación de refresh token
  con detección de reutilización** (ADR-0006 §6, D-26). Cuando un `401` llega en varias peticiones
  a la vez, hay que refrescar **una sola vez** y reintentar las demás con el token nuevo; refrescar
  en paralelo produce rotaciones concurrentes, que el servidor interpreta —correctamente— como
  reutilización de un refresh token y revoca la sesión entera.
- **M7** — búsqueda mientras se escribe: hace falta **cancelar** la petición en vuelo cuando el
  usuario sigue tecleando.
- **M16** — progreso por *polling*.
- **M19** — SSE. ADR-0009 lo trata como canal propio y no tiene por qué compartir cliente HTTP.
- **M17/M18** — audio. Lo sirve el paquete de reproducción con su propia red; no es esta capa.

## Options considered

### 1. `package:http` con un envoltorio propio

El paquete oficial del equipo de Dart, mínimo: `get`/`post`, sin interceptores, sin cancelación,
sin timeouts por petición (se consiguen con `Future.timeout`, que **no aborta la conexión
subyacente**, solo deja de esperarla).

Añadir cabeceras comunes es trivial con un `BaseClient`. Lo que no es trivial es lo de M4: el
refresco único con reintento en cola hay que escribirlo entero —incluido el cerrojo que evita
rotaciones concurrentes—, y es un trozo de concurrencia con consecuencia grave si se equivoca
(cerrar la sesión del usuario). La cancelación de M7 tampoco existe: hay que envolver cada
petición y descartar el resultado, dejando la conexión viva.

### 2. `dio`

Cliente HTTP con **interceptores**, **`CancelToken`**, timeouts de conexión/envío/recepción por
petición, y un tipo de error propio que distingue timeout, cancelación, error de conexión y
respuesta ≥ 400. Es la elección mayoritaria en aplicaciones Flutter con autenticación, y el patrón
de interceptor de refresco con cerrojo está muy recorrido.

El coste es una dependencia más y una superficie de API grande, de la que Melora usaría una parte
pequeña. Su modelo de errores hay que traducirlo igualmente al dominio: `dio` no sabe nada de
`problem+json` ni de la taxonomía de ADR-0002.

### 3. `http` ahora y `dio` cuando duela

Empezar mínimo y migrar en M4. Suena prudente y no lo es: la migración caería justo en el
milestone de sesiones y rotación de tokens —el más delicado de la cadena de autenticación— y
obligaría a reescribir la capa mientras se estrena la lógica que más depende de ella.

## Decision

1. **`dio`** como cliente HTTP de MeloraClient, en su versión estable actual de la serie 5.
2. **Un único punto de salida.** Toda petición pasa por `lib/data/api/` — nadie más construye una
   petición ni conoce `dio`. Fuera de ese directorio no aparece el nombre del paquete, igual que
   `Platform.` solo aparece en `LayoutResolver`. **Una prueba de arquitectura lo comprueba**,
   recorriendo `lib/` como ya hace `test/architecture/` con `Platform.`: si `dio` se filtra a
   `features/`, `state/` o `domain/`, la build falla.
3. **La capa traduce, no decide.** Devuelve resultados de dominio y errores de dominio; no
   contiene reglas de negocio, no navega y no muestra nada. `domain/` sigue sin importar Flutter
   **ni `dio`**.
4. **Errores por `code`, nunca por `detail`** (ADR-0011 §2). El cuerpo `problem+json` se traduce a
   un error de dominio con su `code` estable, y la UI decide el texto y lo localiza. Un cuerpo de
   error que no se pueda interpretar se convierte en un error genérico con el `status`, nunca en un
   éxito.
5. **Tolerancia a lo desconocido** (ADR-0011 §1 y §5, regla 1): los modelos ignoran campos que no
   conocen, y un valor de enumeración desconocido cae en un cubo `unknown` con comportamiento
   seguro definido. Un campo nuevo del servidor **nunca** puede romper un cliente viejo.
6. **`X-Melora-Client` en todas las peticiones**, compuesta una sola vez desde la versión de
   `pubspec.yaml` y la plataforma, con el formato `melora-flutter/<semver> (<plataforma>)` que fija
   ADR-0011 §1.
7. **Tiempos de espera explícitos**, nunca los del sistema. El handshake, que ocurre con el usuario
   mirando una pantalla de "conectando", usa un límite corto; las demás peticiones, el límite por
   defecto de la capa. Los valores concretos viven en la capa, en un solo sitio, no repartidos por
   las llamadas.
8. **El interceptor de sesión llega en M4, no ahora.** M2 no tiene tokens, así que no se escribe un
   interceptor de autenticación "preparado": se escribe cuando exista lo que debe interceptar
   (`.claude/rules/code-style.md`: nada de abstracciones especulativas). Lo que esta decisión
   garantiza es que **habrá dónde ponerlo** sin rehacer la capa.
9. **Sin generación de código**, coherente con ADR-0015 punto 5: nada de `retrofit` ni
   `json_serializable`. Los modelos y su parseo se escriben a mano.
10. **SSE no pasa por aquí.** ADR-0009 define un canal propio; M19 decide su transporte sin quedar
    atado a esta elección.

## Rationale

- **La razón de peso es M4, no M2.** Para un `GET` cualquiera de los dos paquetes sirve y `http`
  sería más pequeño. Pero la rotación de refresh token con detección de reutilización exige
  refrescar **una vez** y reintentar el resto de peticiones en vuelo; hacerlo mal no da un error
  visible, da una sesión revocada de un usuario que no hizo nada raro. Escribir eso a mano sobre
  `http` es reimplementar un interceptor con cerrojo, peor y con menos ojos encima.
- **Cancelar de verdad importa en M7.** `Future.timeout` y descartar el resultado dejan la conexión
  abierta; con búsqueda mientras se escribe eso son peticiones acumuladas contra un servidor
  doméstico.
- **Confinar la dependencia es lo que hace la decisión reversible.** Si `dio` deja de mantenerse o
  estorba, se cambia el contenido de `lib/data/api/` y no se toca ninguna pantalla. La prueba de
  arquitectura es lo que impide que esa frontera se erosione, que es exactamente lo que ya ha
  pasado dos veces en el servidor cuando una comprobación no miraba de verdad.
- **No escribir el interceptor hasta M4** evita el error opuesto: montar la infraestructura
  completa de sesión en el milestone que solo hace un `GET` público.

## Consequences

### Positive

- M4 estrena la rotación de tokens sobre una capa ya en producción, en vez de estrenar las dos
  cosas a la vez.
- La frontera está comprobada por una prueba, no confiada a la disciplina.
- Los errores llegan a la UI como códigos estables y localizables, así que el texto que ve el
  usuario no depende de lo que escriba el servidor.

### Negative / trade-offs

- Una dependencia más, con bastante más superficie de la que Melora usa. Es deuda de mantenimiento
  real: hay que seguir sus versiones mayores.
- `dio` para un único `GET` es desproporcionado **hoy**. La justificación está en M4 y M7, que
  todavía no existen: si el roadmap cambiara y esos milestones desaparecieran, esta decisión
  habría sido exagerada.
- Su modelo de errores no evita escribir la traducción a dominio; ese trabajo hay que hacerlo
  igual.

## Validation / revisit trigger

Se reconsidera esta decisión si:

- el interceptor de refresco de M4 resulta **no** necesitar nada de `dio` que `http` no dé, en cuyo
  caso la dependencia sobra y se retira mientras la superficie de uso siga siendo pequeña;
- `dio` deja de recibir mantenimiento o rompe compatibilidad de forma que cueste más que
  reimplementar la parte usada;
- la prueba de arquitectura que confina el paquete empieza a necesitar excepciones: sería la señal
  de que la frontera del punto 2 está mal puesta, no de que haya que relajar la prueba.

## Enmienda (2026-10-30, M29, D-300)

El `Dio` de sesión nunca envía `Authorization` a un origen distinto del servidor actual. Una petición así se rechaza, no se envía
anónima. Cambiarlo requiere un ADR nuevo. Detalle en `docs/specifications/m29-session-hardening.md` §3.1.
