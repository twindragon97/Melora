# M23a · Revisión y auditoría

Base del diff: `6a0f777f`. Regla: `.claude/rules/milestone-gates.md`. Hallazgos de lectura de código salvo donde se dice medido.

## Rondas

| # | Alcance | Revisión | Auditoría | Arreglos |
|---|---|---|---|---|
| 1 | S0 a S15, C1, C2 (`f0af4702`) | **FAIL** en las tres partes | PASS con un medio | CF1 a CF9, C3, C4 |
| 2 | Esos arreglos (`f1ee7c97`, `37dbdc7e`) | Servidor PASS con un medio; cliente **FAIL** | **FAIL** por un medio, regresión de CF6 | CF10, CF11, CF12, C5 |
| 3 | Esos arreglos (`378859df`, `a9bdc663`) | **FAIL**, dos medios; uno, regresión de CF12 | PASS | CF13, C6 |
| 4 | Esos arreglos (`c5fa4327`, `d0ce046b`) | PASS | PASS | Restos en `improvements.md` §43 |

## Arreglos decididos, en este orden

Una pieza por encargo. Lo escrito aquí vuelve a revisión y auditoría, sólo ese diff.

| Id | Qué | Hallazgos que cierra |
|---|---|---|
| **CF1** | **Parsers.** Filtrar NUL y surrogates, longitud máxima, números acotados a int4, capturar `OverflowError`. Todas las filas descartadas, o `total > 0` sin filas salvo en una página pasada del final: `MALFORMED`, no vacío. En `loved` la fecha no es obligatoria. Registrar `dropped` | Rev. señales H2, M4; auditoría F1 |
| **CF2** | **Barrido de loved.** Sin `@attr`, `MALFORMED`. Al cerrar, borrar sólo si lo leído cuadra con el `total` informado; si no, cerrar sin borrar. Tope de páginas | Rev. señales H1; auditoría F3 |
| **CF3** | **Lector.** Un fallo de datos al guardar va por `record_failure('malformed')` con retroceso; en el grafo, al aplazamiento | Rev. señales M4; auditoría F1 |
| **CF4** | **Pacer.** Devolver la ficha si no se reclamó nada. P0, P1 y P2 esperan el cerrojo con tope; sólo P3-P5 ceden. El cursor avanza sólo con permiso. Anotar éxitos tras aplicar. `_note_success` en un solo sitio. La sonda dentro del cerrojo. `**sent` antes de `method` y `api_key`. Quitar `rate_start` o aplicarlo, y `rate_after_successes` sin llamador | Rev. M22 F1, F2, F3 y bajos |
| **CF5** | **Turnos y evaluación.** No evaluar en un turno sin llamadas salvo adelanto explícito. `_CLAIM_TURN` mira `next_eval_at`. Retroceso en memoria del grafo por `(artista, kind)`, y semilla con fallos repetidos no pendiente | Rev. señales M2, M3, M7 |
| **CF6** | **Grafo y readiness.** Tras conservar por vacío: readiness cuenta por filas, sin mirar `status`, y se reintenta a 24 h. `observed_total` no se pisa con el primer vacío | Rev. señales M1, L1; auditoría F4 |
| **CF7** | **Purga.** `unknown_user` exige que ninguna señal haya tenido éxito desde `failing_since`. Sin `NOTIFY` si no hay cambio, y la búsqueda sólo con usuarios que aún tengan filas | Rev. señales M6, M8 |
| **CF8** | **Evento sin fila.** La relectura del listener deriva el par de `lastfm_link` si no hay fila de readiness, con la misma función que `GET`. Prueba con stream abierto en desvincular y purga | Rev. cliente F2; auditoría |
| **CF9** | **Permisos.** `GRANT` por columnas en la 0046, que aún no se ha aplicado a `melora`. `httpx`/`httpcore` en WARNING. `last_used_at` truncado al día | Auditoría F5, F6 |
| **C3** | **Escrituras del interruptor.** Un PUT en vuelo y como mucho uno pendiente; una lectura anterior a una escritura no toca `_confirmed` | Rev. cliente F3 |
| **C4** | Interruptor sin valor confirmado: atenuado, con reintento, y relee al abrir (en curso) | Rev. cliente F1 |

## Decisiones del orquestador, sin arreglo de código

- **Semillas sólo de `top_artist` en M23a** (rev. señales M5). Se enmienda la spec: el peso completo de §7.2 llega con el perfil de M23b. Un usuario con menos de 5 artistas top y muchos seguidos se queda en `insufficient` hasta entonces. Para la cuenta del owner, 21 artistas, sólo puede cambiar el orden.
- **Evento efímero, no durable** (rev. cliente F4, F5). Va en `improvements.md` §43, a decidir en M23b.
- **`auth_error` enseña «Personalise your Home»** (rev. cliente F6). Es anterior a M23a. Se corrige el texto de A2.
- **Plegado de acentos** (rev. señales L5): lo fija §3. «Beyoncé» y «Beyonce» son dos claves.
- **Rastro de un `unlove` a mitad de barrido** (L2) y **`_ENSURE_*` sin bloquear el vínculo** (L3, auditoría F7): sin datos personales, se aceptan.
- **ADR-0035 §11** dice «GET»: se corrige a POST. Comentarios obsoletos de `home_screen.dart` y `lastfm_controller.dart`: se corrigen con C3.

## Para decidir el owner, sin bloquear

Tras un 29, `r` baja a 0,5 y volver a 1,0 cuesta 3000 llamadas, sin recuperación por tiempo. Una pasada en frío tardaría el doble. Está dentro de lo aprobado como `[SUPOSICIÓN]`.

## Comprobado sin defecto

- **R0 de M22:** ningún scrobble ni love se pierde ni se duplica por el cambio.
- **Cruce entre usuarios o cuentas:** sin hallazgos, en servidor y cliente.
- **Clave de API:** nunca en URL, registros ni excepciones.
- **Autorización y privacidad de la caché compartida:** sin hallazgos.
- **Contrato cliente-servidor y cliente ya instalado:** coinciden; el cliente viejo ignora la clave y el evento nuevos.
