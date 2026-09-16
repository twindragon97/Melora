# Melora — Implementation Plan

Fecha: 2026-09-16 · Estado: **propuesta, pendiente de aprobación del owner**. La implementación sigue bloqueada: ningún agente de implementación se activa hasta que este plan se apruebe.

Base: Discovery Gate cerrado (D-01 a D-48), fase de arquitectura cerrada (D-95) y ADR-0001 a ADR-0014, con ADR-0013 aún en `Proposed`.

---

## 1. Prerrequisitos antes de la primera línea de código

| # | Prerrequisito | Por qué bloquea | Decisión |
|---|---|---|---|
| P1 | **Inicializar el repositorio git** y hacer un commit inicial | `server-engineer`, `flutter-client-engineer` y `test-verifier` están definidos con `isolation: worktree`, que exige git, y `code-reviewer` revisa con `git diff`. Hoy Melora **no es un repositorio git** | **Requiere tu permiso.** No lo hago por iniciativa propia |
| P2 | Crear los esqueletos de `MeloraServer/` y `MeloraClient/` | Hoy solo contienen un README | Parte de la primera tarea de cada fase |
| P3 | Confirmar el *break-glass* del Owner y los valores de arranque | No bloquean empezar, sí cerrar la fase de autenticación | Pendiente tuyo (D-95) |

---

## 2. Orden propuesto y por qué difiere del roadmap

`docs/roadmap.md` se escribió antes de la arquitectura. Tres dependencias descubiertas obligan a ajustarlo. **Reordenar el roadmap canónico es decisión tuya**; esto es la propuesta razonada:

1. **Los tombstones y el journal de seguridad tienen que existir antes del primer borrado de usuario.** El roadmap los situaba implícitamente en endurecimiento (fase 9). Si se implementan después, no se puede reconstruir lo ocurrido y D-86 deja de ser cumplible. **Van con la fase de autenticación.**
2. **La personalización depende del pipeline de matching**, que el roadmap coloca en adquisición (fase 7), después de Last.fm (fase 6). Hay que resolver identidades antes de generar mixes.
3. **La importación de Spotify descarga lo que falta por defecto** (D-31), así que necesita el motor de adquisición, que el roadmap pone después.

---

## 3. Fases

### Fase A — Cliente prop/mock (roadmap fase 1)
- **Alcance:** una app Flutter, dos shells (D-22), navegación real con pila por pestaña e historial en desktop (D-17), design system extraído de los prototipos, y **las pantallas que Discovery destapó y el prototipo no tiene**: crear y editar playlist (D-10), menús de acciones por pista (D-11), onboarding y ajustes de desktop (D-19, D-20), administración en desktop (D-05), índices de biblioteca en móvil (D-18), flujo de importación (D-30) y "Needs your pick" (D-33).
- **Fuera de alcance:** backend real, red, reproducción real.
- **Gate de salida:** todas las rutas aprobadas navegan; `flutter analyze` y tests pasan; documento de mapeo pantalla↔ruta.
- **Agentes:** `flutter-client-engineer` → `test-verifier` → `code-reviewer`.

### Fase B — Fundación del servidor e identidad
- **Alcance:** Python 3.12 + FastAPI + Uvicorn + PostgreSQL (D-54, D-55, D-68); migraciones con advisory lock; **secuencia de arranque con compuerta** (ADR-0010); Identity & Access completo (ADR-0006): login, access/refresh rotatorios con detección de reutilización, sesiones, `permissions[]`, invitaciones, bootstrap del Owner; **auditoría append-only con seudonimización** (D-85); **Security Reconciliation Journal + checkpoint** (D-88, D-90); keyring (D-91).
- **Gate de salida:** **revisión de seguridad obligatoria** (`security-auditor`); tests de autenticación y de aislamiento; una eliminación de usuario produce tombstone, seudonimiza auditoría y deja el journal verificable.
- **Agentes:** `server-engineer` → `test-verifier` → `code-reviewer` → `security-auditor`.

### Fase C — Catálogo, identidad canónica y biblioteca privada
- **Alcance:** `Track`/`Artist`/`Album`/`AudioAsset`/`Artwork`/`ExternalIdentity` con `VariantDescriptor` (ADR-0001); pool global frente a estado privado (D-03); likes, playlists con orden, álbumes guardados, follows, historial (D-10, D-12, D-18); artwork servido por el servidor (ADR-0007).
- **Gate de salida:** **tests de aislamiento** que demuestren que el usuario A no accede al estado privado de B; deduplicación por identidad verificada.

### Fase D — Resolución, matching y búsqueda
- **Alcance:** escalera de resolución y bandas (ADR-0001), algoritmo según `matching-baseline.md` (D-60), `MusicCatalogProvider` sobre YouTube Music (D-32), búsqueda y páginas de artista y álbum con disponibilidad (D-08).
- **Gate de salida:** matching determinista sobre un conjunto de casos fijo; "Needs your pick" cuando la confianza no basta, nunca un match silencioso dudoso.

### Fase E — Adquisición
- **Alcance:** `EnsureAvailability` idempotente, jobs con solicitantes múltiples, **fair scheduling** con reloj virtual, cuotas, lotes y cancelación por bulk (ADR-0005, D-82).
- **Gate de salida:** **Scheduler Concurrency Gate** (ADR-0005 §15): invariantes I1–I15 contra PostgreSQL real, con concurrencia y fallos inyectados. Sin esas pruebas, "nadie monopoliza la cola" es una intención, no una garantía.

### Fase F — Media y streaming
- **Alcance:** almacenamiento direccionado por contenido, `Range`, seeking, transcodificación bajo demanda y caché (ADR-0008), mosaicos de artwork (ADR-0007).
- **Gate de salida:** **prueba de códecs en dispositivo real** (Android y Windows, incluido Windows sin "Web Media Extensions"), que cierra D-70. Hasta entonces la matriz es razonada, no medida.

### Fase G — Tiempo real y congelación del contrato
- **Alcance:** SSE con outbox y replay (ADR-0009), contrato `/api/v1` (ADR-0011).
- **Gate de salida:** **congelar `/api/v1`** solo cuando A–F estén estables; después, cualquier renombrado es incompatible.

### Fase H — Importación de Spotify
- **Alcance:** `SpotifyScraperImportProvider` aislado (D-40), vista previa, importación parcial tolerante (D-53), resincronización manual (D-31).
- **Gate de salida:** importar dos veces no duplica nada; el fallo del proveedor no afecta a catálogo, reproducción ni descargas.

### Fase I — Last.fm y personalización
- **Alcance:** vinculación con HTTPS estricto y fallo cerrado (D-63), scrobbling con outbox idempotente (D-43), loved bidireccional (D-44), presupuestos de caché y de API (D-64, D-67), motor de mixes y readiness (ADR-0014).
- **Gate de salida:** revisión de seguridad de la vinculación y de los secretos; una pasada con pistas pendientes **no modifica ningún like**.

### Fase J — Endurecimiento y despliegue
- **Alcance:** backup y restauración completos con reconciliación (D-86, D-93, D-94), observabilidad, `docker-compose`, documentación de operador, rendimiento y revisión de seguridad final.
- **Gate de salida:** una restauración de prueba **no resucita** una cuenta eliminada, deja la auditoría seudonimizada y no abre tráfico hasta validar los invariantes.

---

## 4. Qué NO entra en v1

Reproducción offline en el dispositivo (D-04) · funciones sociales (D-46) · control remoto entre dispositivos (D-76) · notificaciones fuera de la app (D-75) · importación de música local del servidor (D-16) · portadas personalizadas y playlists colaborativas (D-10) · detección automática de lanzamientos (D-12).

---

## 5. Bloqueos por ámbito, no globales

| Asunto | Qué bloquea |
|---|---|
| Licencia (ADR-0013) | **Publicación y distribución.** No bloquea desarrollo |
| Prueba de códecs | Cierre de la fase F. No bloquea B–E |
| Confirmación escrita de HTTPS de Last.fm | Nada: el diseño ya falla cerrado. Solo retira un riesgo |
| Atribución oficial de Last.fm | Publicar la integración, no desarrollarla |
| *Break-glass* del Owner | Cierre de la fase B |
| `git init` | **Todo**, porque los agentes trabajan en worktree |

---

## 6. Riesgos principales durante la implementación

- **El matching es la pieza más cargada y frágil**, y un error contamina la pool compartida de todos.
- **Dos integraciones no documentadas** (scraper de Spotify y APIs internas de YouTube Music) que se rompen con despliegues ajenos.
- **La equidad del planificador solo se demuestra con pruebas de concurrencia reales**, no con pruebas secuenciales.
- **La restauración es la operación más delicada del sistema**: toca seguridad, privacidad y obligaciones contractuales a la vez.
- **Alcance de v1 amplio**: conviene revisar al final de la fase C si hay que recortar.
