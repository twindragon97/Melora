# Melora — Implementation Plan

Fecha: 2026-09-16 · Versión: **v3, vertical slices con validación manual del owner**
`Architecture Gate` = **CLOSED** · `Implementation Gate` = **OPEN** (aprobado el 2026-09-16) · `UI_GATE` = **PENDING**

**Único milestone autorizado: M0.** Ningún milestone posterior puede empezar sin el **APROBADO** explícito del owner, aunque M0 esté técnicamente terminado.

Base: Discovery Gate cerrado (D-01 a D-48), Architecture Gate cerrado (D-95), ADR-0001 a ADR-0014 (0013 en `Proposed`).

---

## 1. Principio general

```
UI completa primero
        ↓
   Owner approval  (UI_GATE)
        ↓
implementar UNA funcionalidad completa end-to-end
        ↓
tests automáticos → code review → security review si aplica
        ↓
MANUAL ACCEPTANCE TEST (lo ejecuta el owner)
        ↓
corregir hasta que todo esté bien
        ↓
   Owner approval  (OWNER_GATE)
        ↓
siguiente funcionalidad
```

**Prohibido:** implementar muchos módulos, conectarlo todo al final y descubrir decenas de bugs acumulados. **Prohibido** el desarrollo horizontal de "todo el backend, luego todo Flutter, luego integrar".

**Regla absoluta:** si `owner_approval != APPROVED`, el siguiente milestone **NO PUEDE EMPEZAR**. Ni aunque los tests automáticos, el code review y la revisión de seguridad estén en verde.

---

## 2. Tipos de milestone

Todos tienen Owner Gate. Lo que cambia es **qué se prueba a mano**, no si hay aprobación.

| Tipo | Qué es | Acceptance manual del owner |
|---|---|---|
| **UI** | M0 | Recorrido visual completo en Android y Windows |
| **Vertical slice** | M2 en adelante, salvo los internos | End-to-end desde el cliente: la feature se usa como la usaría un usuario |
| **Técnico / interno** | M1, M5b, M11 | **Operativo o de seguridad**: arrancar, inspeccionar, provocar fallos, verificar garantías. **No se inventa una integración Flutter artificial** |

Un milestone técnico **no se aprueba con tests de backend a secas**: entrega comandos exactos, salidas esperadas y comprobaciones que el owner ejecuta y verifica por sí mismo.

---

## 3. Prerrequisitos

| # | Prerrequisito | Estado |
|---|---|---|
| P1 | Repositorio Git inicializado, sin remote | ✅ baseline **`4f792d7`** |
| P2 | `downtify/` fuera del repositorio (GPL-3.0 de terceros, D-01/D-60) | ✅ hecho |
| P3 | `.env.example` verificado por el owner | ⏳ pendiente; sigue fuera de Git |
| P4 | Esqueleto de `MeloraClient/` | Primera tarea de M0 |
| P5 | Esqueleto de `MeloraServer/` | Primera tarea de M1 |

---

## 4. M0 — UI/UX completa (mocks, sin backend)

**Objetivo:** que el owner vea y pruebe **toda** la aplicación antes de que exista servidor real.
**Plataformas:** Android y Windows. **Datos:** mocks y fixtures deterministas. **Sin backend, sin red, sin reproducción real.**

| Bloque | Debe incluir |
|---|---|
| Acceso | onboarding · conexión al servidor · login |
| Navegación | home · search · artistas · álbumes · listas de pistas · biblioteca |
| Biblioteca | playlists · crear · editar · liked songs · álbumes guardados · artistas seguidos |
| Descargas | Download · Download all · queued · downloading · progreso · failed · Try again · **Needs your pick** |
| Reproducción | player completo y mini-player |
| Configuración | settings · administración |
| Integraciones | importación de Spotify · vinculación de Last.fm · estados de Last.fm · mixes |
| Transversales | loading · vacío · error · restringido por permisos · deshabilitado |

**Agentes:** `flutter-client-engineer` → `test-verifier` → `code-reviewer`.
**Gate:** `UI_GATE = OWNER_APPROVED`. Si el owner detecta diseño incorrecto, navegación confusa, un estado visual que falta o un comportamiento distinto del esperado, **no se avanza**.

---

## 5. Metodología de vertical slice (M2 en adelante)

```
revisar la UI aprobada de esa feature
        ↓
backend mínimo necesario → persistencia → API
        ↓
Flutter conectado a la API real
        ↓
tests backend → tests Flutter → tests de integración
        ↓
code review  (+ security review si toca superficie sensible)
        ↓
OWNER TEST PACKAGE → el owner ejecuta los tests manuales
        ↓
Owner approval
```

**No se cierra un milestone parcialmente.** Si hay un bug dentro del alcance: `OWNER_GATE = BLOCKED`.

---

## 6. Roadmap de milestones

| ID | Milestone | Tipo | Depende de |
|---|---|---|---|
| **M0** | UI/UX completa con mocks | UI | — |
| **M1** | Technical Foundation | Técnico | M0 |
| **M2** | **Handshake** (primera vertical slice real) | Slice | M1 |
| **M3** | Login | Slice | M2 |
| **M4** | Sesión, refresh, remember device, logout | Slice | M3 |
| **M5** | Bootstrap, permisos y roles | Slice | M4 |
| **M5b** | **Bases de seguridad**: auditoría, tombstones, Security Reconciliation Journal, seudonimización | Técnico | M5 |
| **M6** | Catálogo: artista, álbum, pista | Slice | M5 |
| **M7** | Búsqueda | Slice | M6 |
| **M8** | Biblioteca privada: base de la biblioteca e historial de escucha (D-163) | Slice | M6, M17, M18 |
| **M9** | Playlists | Slice | M8 |
| **M10** | Likes, álbumes guardados, follows | Slice | M8 |
| **M11** | Matching | Técnico | M6 |
| **M12** | Needs your pick | Slice | M11 |
| **M13** | Descarga de una pista | Slice | M11, M5b |
| **M14** | Download all y `BulkDownloadRequest` | Slice | M13 |
| **M15** | Cola, fairness y repriorización | Slice | M14 |
| **M16** | Progreso individual y de lote (sobre el tiempo real de M19, D-222; alcance en D-271) — **APROBADO** (2026-10-28) | Slice | M15 |
| **M17** | Streaming **y reproducción mínima** (D-119) | Slice | M13 |
| **M18** | Player: la *experiencia* (cola, seek, miniplayer) — la reproducción ya existe en M17 (D-119) | Slice | M17 |
| **M19** | SSE y tiempo real (sustituye el *polling* de M16) | Slice | M16, M18 |
| **M20** | Importación de Spotify (playlist, álbum y canción; D-280..D-285) — **APROBADO** (2026-10-29) | Slice | M14 |
| **M21** | Vinculación de Last.fm | Slice | M5b |
| **M22** | Scrobbling y sincronización de loved | Slice | M21, M18, **M10** |
| **M23** | Personalización y mixes | Slice | M22, M11 |
| **M24a** | **Administración de usuarios**: usuarios, invitaciones, roles, desactivar y eliminar, operaciones de Owner | Slice | M5b |
| **M24b** | **Administración de instancia y proveedores**: ajustes del servidor, credenciales de proveedor, configuración | Slice | M24a, M13, M21 |
| **M24c** | **Administración de descargas**: cola global, pausa y reanudación, reordenar prioridades, atribución visible para admin | Slice | M24a, M15 |
| **M25** | Backup, restauración y recuperación | Técnico | M5b, M24a |
| **M26** | Endurecimiento y preparación de release | Técnico | todos |
| **M27** | Carátulas: artwork servido por el servidor, BlurHash y carga progresiva (D-245–D-248), **antes que M16** — **APROBADO** (2026-10-27) | Slice | M17, M19 |
| **M28** | Mosaicos de playlists (ADR-0007 §6), **después de M16** (D-248) — **APROBADO** (2026-10-28) | Slice | M27, M9 |

### Ajustes documentados

1. **M5b separado y adelantado.** `Delete User` no puede existir antes de auditoría, tombstone, Security Reconciliation Journal, seudonimización y reconciliación. Como **M24a incluye eliminar usuarios**, esas bases no pueden esperar a M25.
2. **Catálogo (M6) antes que búsqueda (M7).** Una fila de resultados debe proyectar disponibilidad (D-08, D-83) y admitir like sin audio (D-38): ambas cosas exigen entidades canónicas. Al revés habría que rehacer la búsqueda. **Cómo se prueba M6 sin búsqueda: §8.**
3. **M16 entrega progreso por *polling*; M19 lo sustituye por SSE.** Coherente con ADR-0009, que exige *polling* como modo degradado obligatorio: no es trabajo desechable.
4. **M22 depende también de M10.** La sincronización bidireccional de loved tracks escribe y lee **likes privados de Melora** (D-44), así que el like debe existir antes como feature aprobada. No se implementa `Last.fm Loved → Melora Like` antes de que exista `Melora Like`.
5. **M24 dividido en tres slices.** "Administración" era demasiado amplia para la filosofía incremental. Cada una tiene implementación, tests automáticos, Owner Test Package y aprobación **antes** de pasar a la siguiente.
6. **Infraestructura de proveedores ≠ UI de administración de proveedores.** La configuración mínima que necesite una feature anterior —YouTube Music, yt-dlp, adquisición de audio, credenciales de proveedor, Last.fm— **se implementa en su propio milestone** (M13 para la adquisición, M21 para Last.fm) y **no espera artificialmente a M24b**. **M24b es la capacidad administrativa end-to-end** para consultar y modificar esa configuración **desde MeloraClient**, reutilizando la infraestructura ya creada. Por eso M24b depende de M13 y M21, y **ninguna feature anterior depende de M24b**: la dependencia va en un solo sentido y el grafo no tiene ciclos.

7. **M19 adelantado a justo después de M14 (owner, 2026-10-20, D-222).** La prueba de M14
   mostró que el *polling* no basta para ver estados y progreso con fidelidad, y el owner
   quiere que los fallos de sincronización no se confundan con los de M15/M16. Al hacerse
   antes, M19 deja de depender de M16: M16 (progreso de lote) se construirá ya sobre el
   canal en tiempo real, y el *polling* que queda es el modo degradado de ADR-0009 (lo
   dejó M14). El progreso por pista ya se entregó en M14 (D-224).

### Grafo de dependencias

```
M0 ─ UI aprobada
 └─ M1 foundation (técnico)
     └─ M2 handshake
         └─ M3 login
             └─ M4 sesiones
                 └─ M5 permisos/roles
                     ├─ M5b bases de seguridad (técnico)
                     │    ├─ M13 descarga ─ M14 bulk ─ M15 cola ─ M16 progreso
                     │    ├─ M21 Last.fm ─┐
                     │    ├─ M24a admin de usuarios ─┬─ M24b admin de instancia y proveedores
                     │    │                          └─ M24c admin de descargas
                     │    └─ M25 backup/restore
                     └─ M6 catálogo ──┬─ M7 búsqueda
                                      ├─ M8 biblioteca ─┬─ M9 playlists
                                      │                 └─ M10 likes/álbumes/follows ─┐
                                      └─ M11 matching (técnico) ─┬─ M12 needs your pick
                                                                 └─ M13 descarga
M13 ─ M17 streaming ─ M18 player ─┐
M10 + M18 + M21 ─────────────────→ M22 scrobbling/loved ─ M23 personalización
M16 + M18 ─ M19 SSE
M14 ─ M20 importación de Spotify
M15 ─ M24c   ·   M13 + M21 ─ M24b
todos ─ M26 endurecimiento
```

**Comprobación del grafo:** ninguna feature anterior depende de M24b, así que no hay ciclos · M13 y M21 traen su propia configuración de proveedor · M22 ya no precede a M10 · M24b y M24c solo empiezan tras M24a · M25 nunca precede a M5b · ningún milestone que exponga borrado de usuario precede a M5b · M7 nunca precede a M6 · M23 nunca precede a M11 ni a M22 · M20 nunca precede a M14.

---

## 7. M1 — Technical Foundation: qué prueba el owner

M1 **no tiene integración Flutter**, y no se inventa ninguna. Sus pruebas manuales son **técnicas**:

| Comprobación | Qué verifica el owner |
|---|---|
| Arrancar el stack | `docker compose up` levanta `api`, `worker` y `postgres` |
| API viva | El endpoint de salud responde; la API sirve por el puerto esperado |
| PostgreSQL | Conexión correcta, base creada, extensiones necesarias presentes |
| Migraciones | Se aplican en limpio; **volver a ejecutarlas no cambia nada** |
| Reinicio | Tras `restart`, el servicio vuelve sin intervención y sin perder esquema |
| Fallo y recuperación básicos | Con Postgres caído, `api` **no** sirve tráfico y lo indica; al volver Postgres, se recupera |
| Fronteras | La prueba de arquitectura falla si el framework se filtra fuera de `interfaces/http/` |

**Gate:** los siete puntos verificados por el owner, más tests automáticos y code review en verde.

---

## 8. M6 — Cómo se prueba el catálogo antes de que exista la búsqueda

Requisito del owner: **ningún milestone se aprueba solo con tests de backend si su resultado final se ve en el cliente**. M6 se entrega con acceso real desde MeloraClient.

**1. Semilla determinista y protegida.** Comando de desarrollo `melora seed --demo-catalog`, que carga un catálogo pequeño, fijo y reproducible: unos pocos artistas, sus álbumes y sus pistas, con artwork y con pistas **sin audio** para poder ver el estado `NOT_AVAILABLE`.

**Guardas obligatorias contra ejecución accidental.** No basta con excluirlo de la imagen de producción. Se exigen las cuatro:

1. **Guarda de entorno:** si el entorno declarado **no es `development`**, el comando **se niega a ejecutarse**, termina con error y **no escribe nada**. No existe bandera que lo fuerce.
2. **Guarda de contenido:** si la base de datos ya contiene catálogo real —cualquier fila no marcada como demo—, el comando **se niega a ejecutarse**. Los datos demo **nunca se mezclan** con un catálogo real.
3. **Marcado explícito:** cada fila sembrada lleva una **marca de origen demo** y un identificador de lote. Es inequívocamente identificable en base de datos y en administración, y **nunca se confunde con catálogo real**.
4. **El comando no se registra** en la imagen de producción.

**Propiedades exigidas:** **determinista** (identificadores y contenido fijos: la misma semilla produce siempre el mismo resultado) · **idempotente** (ejecutarlo dos veces no duplica nada ni cambia el resultado) · **solo desarrollo** · **claramente identificable** · **reversible** con `melora seed --reset-demo-catalog`, que elimina exactamente las filas de ese lote y deja la instancia como estaba.

**2. Endpoints mínimos de navegación, no de búsqueda.** Lectura pura, sin ranking ni consulta de texto: listar artistas, ver un artista con sus álbumes, ver un álbum con sus pistas.

**3. Punto de entrada en el cliente.** La sección Biblioteca del cliente muestra en M6 una entrada **Catálogo** que lista los artistas sembrados, de modo que el owner navega **artista → álbum → lista de pistas** sin buscador. En M7 esa entrada se sustituye por la búsqueda real. **Ajustado por D-141 (2026-10-14): se mantiene junto a la búsqueda hasta M8**, porque es la única forma de ver qué hay en el servidor.

**Qué comprueba el owner en pantalla:** que artista, álbum y pista se ven con sus datos y su artwork; que una pista sin audio aparece como no disponible con su acción **Download visible pero deshabilitada**; que la misma semilla produce siempre el mismo resultado; y que los datos vienen del servidor real, no de los mocks de M0.


**Controles de una feature que aún no existe (aclaración del owner, 2026-09-16).** Durante M6, el control **Download** de una pista no disponible se muestra **visible pero deshabilitado**, con un estado visual coherente con la UI aprobada en M0. **No se simula que la descarga funciona** ni se deja un control que parezca operativo y no haga nada. En **M13** ese control se habilita contra la implementación real y se valida con su propio Owner Test Package. La misma regla aplica a cualquier control cuya feature llegue en un milestone posterior.
El mismo criterio se aplica a cualquier milestone interno cuyo efecto acabe siendo visible: **M11 Matching** se prueba de forma operativa, pero su resultado visible (`Needs your pick`) se valida en pantalla en **M12**.

---

## 9. Metodología de Manual Acceptance Test

**Formato obligatorio de cada test:**

| Campo | Contenido |
|---|---|
| `Test ID` | `M<milestone>-<nn>` |
| `Name` | Nombre corto |
| `Purpose` | Qué se comprueba y por qué importa |
| `Preconditions` | Estado exacto previo: servicios, usuarios, datos |
| `Steps` | Pasos numerados, uno por acción |
| `Expected` | **Resultado esperado de CADA paso** |
| `Pass criteria` | Cuándo se considera superado |
| `Failure evidence` | Qué capturar si falla: logs, capturas, IDs |

```
TEST M3-01 — Login correcto
Purpose:       comprobar que un usuario válido puede iniciar sesión.
Preconditions: - MeloraServer arrancado
               - usuario test_user creado
               - MeloraClient conectado al servidor
Steps:
  1. Abre la pantalla Login.
  2. Introduce test_user.
  3. Introduce la contraseña correcta.
  4. Pulsa Login.
Expected:
  1. La pantalla carga correctamente.
  2. No aparece error de validación.
  3. El botón Login entra en estado de carga.
  4. El servidor responde correctamente.
  5. La sesión queda creada.
  6. Flutter navega a Home.
  7. Login deja de aparecer.
Pass:          todos los Expected se cumplen.
Evidence:      captura de pantalla y log del servidor de la petición de login.
```

**Categorías a evaluar en cada milestone**, justificando las que no apliquen:

`HAPPY PATH` · `ERROR PATH` · `EDGE CASES` · `PERMISSIONS` · `MULTIUSER` · `OFFLINE / NETWORK FAILURE` · `SERVER FAILURE` · `RETRY` · `CANCELLATION` · `IDEMPOTENCY` · `DUPLICATION` · `INVALID INPUT` · `TIMEOUT` · `RESTART` · `SESSION EXPIRY`

---

## 10. Plantilla del OWNER TEST PACKAGE

```
A. Summary              — qué se implementó
B. Environment          — servicios a levantar, comandos exactos, URLs, usuarios y datos de prueba
C. Manual Test Cases    — lista completa, con el formato del §9
D. Expected Results     — resultado esperado por paso
E. Critical Regression  — qué funcionalidades anteriores volver a revisar (lista corta)
F. Logs / Diagnostics   — dónde mirar y qué copiar
G. Known Issues         — vacío salvo aprobación explícita del owner
H. Approval Request
```

Termina **siempre** con:

> Milestone X está listo para tu validación.
> No avanzaré al siguiente hasta que respondas APROBADO.

---

## 11. Regla STOP y flujo ante un fallo

**STOP inmediato** ante: bug, crash, error, resultado distinto del `Expected`, UI distinta de la aprobada, funcionalidad incompleta, comportamiento confuso, algo que no funciona como el owner esperaba, o un caso no contemplado.

```
reproducir → recoger logs y evidencias → diagnosticar causa raíz → arreglar
   → añadir o actualizar test automático → code review → re-ejecutar tests automáticos
   → re-ejecutar los tests manuales afectados → smoke de regresión → esperar aprobación
```

**Prohibido** "lo arreglamos más adelante", salvo aprobación explícita como `deferred`, `out of scope` o `non-blocking known issue`.

**Si el owner dice "no era esto lo que esperaba"**, aunque no sea técnicamente un bug: se detiene el avance y se determina si contradice la UI aprobada, Discovery o un ADR, o si la expectativa no estaba documentada. Si hay que cambiar comportamiento, **primero se actualizan la decisión, el ADR y este plan**, y después el código.

---

## 12. Registro de bugs

`docs/quality/bug-log.md`: `bug_id` · `milestone` · `date` · `reproduction_steps` · `expected_behavior` · `actual_behavior` · `logs/evidence` · `severity` · `root_cause` · `fix` · `regression_test` · `verification_status` · `owner_retest_status`.

---

## 13. Estrategia de regresión

Tras cada milestone: **suite de la feature** más **suite acumulativa de smoke**. Lo que el owner probó a mano en un milestone se **automatiza** en el siguiente. El owner solo repite una **lista corta de CRITICAL MANUAL REGRESSION TESTS**: lo que ninguna automatización cubre bien, como percepción visual, fluidez o decodificación real de audio en dispositivo.

---

## 14. Registro de estado por milestone

`docs/quality/milestones.md`:

```
status               READY_FOR_OWNER_TEST | COMPLETE | BLOCKED
automated_tests      PASS | FAIL
code_review          PASS | BLOCK
security_review      PASS | BLOCK | N/A
manual_acceptance    PENDING | PASS | FAIL
owner_approval       PENDING | APPROVED | REJECTED
known_issues         none | lista
```

---

## 15. Pruebas manuales obligatorias por área

**Descargas y lotes (M13 a M16, M20, M24c).** Se mantiene íntegro lo aprobado: Download · Download all · `BulkDownloadRequest` · estados por pista · `DownloadJobs` compartidos · fair scheduling · proyección visible por usuario · enmascaramiento de privacidad · sin jobs duplicados · Needs your pick · `failed` ≠ Needs your pick · prioridad relativa al bulk · cancelación por relación de bulk.
Pruebas: descarga simple · petición duplicada · misma pista pedida por dos usuarios · Download all · bulks solapados · cancelar un bulk · el job compartido sobrevive · cola · repriorización · pista fallida · Needs your pick · privacidad entre usuarios.

**Streaming (M17, M18).** End-to-end real: `MeloraServer` → `Range` y media ticket → `MeloraClient` → **decoder real**. Pruebas: play · pause · seek · cambio de pista · buffering · interrupción de red · resume · compatibilidad de códecs · elección de calidad · *fallback* de transcodificación. **En Android y Windows.**

> **Repartido el 2026-10-12 (D-119, D-120).** Este párrafo mezclaba dos
> milestones y una prueba que ya no aplica:
>
> - **M17** se queda con `Range`, media ticket, **decoder real** y
>   compatibilidad de códecs — lo mínimo para que suene, sin UI de player. Es
>   lo que hace cumplible el gate de códecs, que el plan ya ponía en M17.
> - **M18** se queda con play · pause · seek · cambio de pista · buffering ·
>   interrupción de red · resume: la *experiencia* del player.
> - **Elección de calidad y *fallback* de transcodificación salen de ambos** y
>   se van con la preferencia de D-72. D-70 dejó la lista de disparadores de
>   T2 con uno solo, y esa preferencia no existe todavía en el código.

**SSE y tiempo real (M19).** Pruebas: reconexión · replay · ausencia de fuga entre usuarios · progreso de descarga · progreso de lote · eventos de sesión · *fallback* a polling.

> **D-107**: entre los `eventos de sesión` entra echar al dispositivo cuyo
> acceso se revoca desde otro. Ojo a un detalle medido el 2026-10-03: el
> cliente **no escucha el ciclo de vida**, así que volver del segundo plano no
> revalida nada. Si M19 solo cubre "mientras el stream está abierto", ese gesto
> — el más común en un móvil — se queda fuera.

---

## 16. Estabilidad de `/api/v1`

Una vez estabilizado un contrato: **sin renombrados incompatibles, sin eliminar campos y sin cambios semánticos que rompan**, salvo versionado. **Sí se permiten extensiones aditivas compatibles hacia atrás.**

---

## 17. Tabla única de defaults operativos

| Setting | Default propuesto | Unidad | ¿Configurable? | Motivo | Origen | Revisit trigger | Estado |
|---|---|---|---|---|---|---|---|
| `per_user_slot_share` | 50 | % de slots | Sí | Que un usuario no ocupe todos los slots | D-83, ADR-0005 §5.10 | Scheduler Concurrency Gate | **Approved** |
| `claim_scan_limit` | 16 | intentos | Sí | Cota del bucle de reclamación | D-83, ADR-0005 §5.2.2 | Workers ociosos con cola | **Approved** |
| `lock_timeout` | 5 | s | Sí | Evitar espera indefinida en el advisory lock | D-83, ADR-0005 §5.9 | p95 del lock > 100 ms | **Approved** |
| `classid` 1–5 | 1 a 5 | entero | Sí | Espacio de claves sin colisión | D-83, `advisory-lock-keys.md` | Nueva clave o cambio de alcance | **Approved** |
| Artwork: TTL temporal | 7 | días | Sí | Caché de búsqueda | D-59 | Presupuesto agotado | **Approved** |
| Artwork: gracia de huérfanos | 30 | días | Sí | Evitar pérdidas por borrado transitorio | D-59 | — | **Approved** |
| Artwork: presupuesto | sin cifra universal | GB | Sí, por admin | El owner rechazó un valor fijo | D-59 | — | **Approved** |
| Retención de atribución de descargas | 30 | días | Sí, por Owner | Operar sin vigilar | D-58 | Incidencia no auditable | **Approved** |
| Invitaciones terminales | 30 | días | Sí | No son registro de auditoría | D-92 | — | **Approved** |
| **Last.fm: umbral de aviso** | **40** | MB | Sí | Aviso al admin y purga LRU | D-64 | Medida real de bytes | **Approved** |
| **Last.fm: TOPE INTERNO DURO de caché** | **50** | MB | Sí | **Al alcanzarlo: limpieza, desalojo y se rechaza el crecimiento de la caché.** No es un objetivo blando | D-64 | Reinterpretación del cap del ToS | **Approved** |
| Last.fm: techo externo del ToS | 100 | MB | No | Límite contractual que nunca debe alcanzarse | D-64, ToS 4.3.4 | Cambio del ToS | **Approved** |
| Last.fm: reparto de API | 20 / 80 | % interactivo/fondo | Sí | Preservar lo interactivo | D-67 | Errores 29 recurrentes | **Approved** |
| `audit.retention_days` | 730 (mínimo duro 180) | días | Sí | Trazabilidad administrativa | ADR-0006 §13.5 | Coste o requisito legal | **Pending approval** |
| Outbox de scrobbles: ventana de envío | 14 | días | Sí | Cuánto dura una caída antes de perder scrobbles | ADR-0012 §4 | Pérdidas medidas | **Pending approval** |
| Outbox: retención de lápidas | 14 | días | Sí | Evitar duplicados por reenvío tardío | ADR-0012 §4 | Duplicados medidos | **Pending approval** |
| Outbox: intentos máximos | 10 | intentos | Sí | Abandono de un envío | ADR-0012 §4 | — | **Pending approval** |
| `max_active_requests_per_user` | sin fijar | solicitudes | Sí | Evitar monopolio sin limitar el tamaño del lote | D-57 | Cola saturada | **Pending approval** |
| `ytm_background_resolutions_per_hour` | 120 | por hora | Sí | Tope global de resoluciones | ADR-0014 §3.3 | Rate limiting de YouTube Music | **Pending approval** |
| `lastfm_calls_per_generation` | 30 | llamadas | Sí | Coste por generación de mix | ADR-0014 | Presupuesto agotado | **Pending approval** |
| `mix_new_resolutions_per_run` | 10 | por usuario y tanda | Sí | Acotar el fan-out | ADR-0014 | Mixes que se llenan despacio | **Pending approval** |
| Readiness: umbrales | 35 y 65, histéresis 5 | puntos | Sí | `insufficient`/`warming`/`ready` | D-74, ADR-0014 | Calibración con datos reales | **Pending approval** |
| Access token | 15 | min | Sí | Ventana de revocación | D-26 | — | **Pending approval** |
| Refresh con "Remember this device" | 90 | días | Sí | Comodidad frente a exposición | D-26 | — | **Pending approval** |
| Argon2id | 64 MiB, t=3, p=1 | parámetros | Sí | Coste de hashing | ADR-0006 | Hardware objetivo | **Pending approval** |
| `loved_initial_import_jitter` | 30 | min | Sí | Escalonar importaciones iniciales | ADR-0012 §5 | Estampida al vincular | **Pending approval** |
| Tamaño canónico de artwork | sin fijar | px | Sí | Depende de los diseños reales | D-78 | Estudio de diseños | **Pending approval** |

**Regla:** ningún valor `Pending approval` se convierte en definitivo por inercia.

---

## 18. Garantías aprobadas que este plan preserva

Architecture Gate cerrado · estados `Accepted` de los ADR · registro de advisory locks · **Scheduler Concurrency Gate** (bloquea cerrar M15) · revisiones de seguridad obligatorias · **break-glass** del Owner con sus ocho requisitos y cuatro prohibiciones · `disable` ≠ `delete` ≠ cancelar solicitudes · Security Reconciliation Journal · tombstones · seudonimización de auditoría · **gate de códecs en dispositivo real** (bloquea cerrar M17) · tabla de defaults · la licencia bloquea publicar, no desarrollar.

---

## 19. Bloqueos y decisiones pendientes

| Asunto | Tipo de bloqueo |
|---|---|
| `UI_GATE` | **Bloquea empezar M1** |
| Licencia (ADR-0013) | **Bloquea publicar y distribuir.** No bloquea desarrollar |
| Prueba real de códecs | **Bloquea cerrar M17.** No bloquea empezarlo. *(Cumplible desde D-119: M17 incluye reproducción mínima con decoder real.)* |
| Scheduler Concurrency Gate | **Bloquea cerrar M15** |
| Diseño del *break-glass* | **Bloquea cerrar M5b** y la recuperación de M25 |
| Defaults `Pending approval` | **Bloquea cerrar** el milestone que los use |
| `.env.example` sin verificar | **Bloquea** solo su inclusión en Git |
| Atribución oficial de Last.fm | **Bloquea publicar** la integración, no desarrollarla |
| Confirmación escrita de HTTPS de Last.fm | No bloquea nada: el diseño ya falla cerrado |

---

## 20. Estado de Git

- Baseline **`4f792d7`** — *architecture baseline before implementation*. **Intacto**: sin `amend`, sin `rebase`.
- Este plan va en un **segundo commit**, cuando el owner lo apruebe.
- **Sin remote. No publicado.** `.env.example` sigue fuera de Git hasta confirmación manual.
