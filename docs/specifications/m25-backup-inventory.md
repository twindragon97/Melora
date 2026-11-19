# M25 · Qué hay que respaldar, medido en la instancia real (2026-11-19)

Inventario previo a decidir nada. Todo lo de aquí está **medido** en la pila del owner (`docker compose` de
`MeloraServer`), no inferido. Es la entrada de la fase de descubrimiento de M25; el alcance lo decide el owner
después, con la investigación de `docs/research/m25-backup-research.md` delante.

## 1. Lo que ocupa cada sitio

| volumen | tamaño | qué es | ¿reconstruible sin copia? |
|---|---|---|---|
| `pgdata` | **212,9 MB** | PostgreSQL entero: `melora` (la del owner) **y** `melora_ci` (la de pruebas) | **No.** Es el estado del servidor |
| `media` | **832,5 MB** | el audio descargado, por sha256 en `/data/media/audio/<2>/<2>/<sha>.m4a` | En teoría sí (re-descargando), en la práctica es lo que más tarda |
| `artwork` | **139,4 MB** | carátulas servidas (M27) | Sí, se vuelven a traer |
| `toolchain` | 75,9 MB | binarios de herramientas (yt-dlp y compañía) | Sí, se reinstalan |
| `instance` | 28 KB | `journal.jsonl`: el diario de reconciliación de seguridad, **append-only** | **No** |
| `keyring` | 12 KB | `secret.key` (**45 bytes**) y `journal.checkpoint` | **No, y es insustituible** |
| `cache` | 4 KB | vacío | Sí |

**Total de lo propio de Melora: ~1,26 GB.** Conviene decirlo porque es fácil confundirse: la pantalla de Perfil
dice «214 GB used of 1.1 TB» y **eso es el disco del owner**, no Melora.

**Consecuencia inmediata:** hoy una copia completa cabe de sobra en cualquier sitio, así que el alcance no está
limitado por el tamaño. Lo que crecerá es `media`, en proporción a las descargas.

## 2. El hallazgo que condiciona todo: 45 bytes que no se pueden regenerar

`keyring/secret.key` es la **clave raíz** de la que se derivan por HKDF las cinco subclaves de ADR-0006 §10
(`platform/keyring.py:77`). Su propio docstring lo dice: con `INSTANCE_SECRETS` o `USER_SECRETS` perderla «dejaría
sin descifrar los secretos guardados»; con `TOMBSTONE` es peor, porque **un digest de tombstone no se puede
recalcular** —el `user_id` ya no existe— «y quedaría inservible para siempre».

El dilema es real y no tiene salida gratuita: **sin** la clave no se restauran los secretos; **con** la clave
dentro del mismo artefacto, el cifrado no sirve de nada, porque quien se lleve la copia se lleva las dos cosas.

**Corrección a la primera versión de este documento (2026-11-19).** Lo planteé como si estuviera por decidir, y
no lo está: **ADR-0004 §6.1 ya eligió la opción A** —el volcado lleva los secretos cifrados y el llavero **no
viaja con ningún backup**, lo guarda el operador por otro canal y otro soporte— y §8.1 fija el contenido completo
de la copia. Lo que sí sigue abierto, y está escrito así en el propio ADR, es que **§6.1 está «PENDIENTE DE
CONFIRMACIÓN DEL OWNER»**. O sea que la pregunta no es qué hacer, sino que él confirme lo elegido.

## 3. Dos cosas medidas que afectan al cómo

- **`pgdata` contiene también `melora_ci`**, la base de pruebas. Una copia a nivel de volumen se la llevaría
  entera; un volcado lógico de `melora` sola, no. Es una diferencia real de tamaño y de limpieza.
- **El diario de instancia es append-only y tiene un checkpoint en otro volumen** (`instance/journal.jsonl` y
  `keyring/journal.checkpoint`). O sea que esos dos ficheros son **consistentes entre sí**: copiarlos en momentos
  distintos puede dejar una pareja incoherente.

## 4. Lo que todavía NO está medido

- Si el journal tolera que el checkpoint sea más antiguo que el diario (o al revés), y qué hace al arrancar.
- Qué pasa al restaurar una base cuyo `alembic_version` sea **más viejo** que el código de la imagen. **Medido en
  parte el 2026-11-19:** el orden de la preparación de `api` es `apply_migrations()` → relleno de digests →
  arranque del diario → bootstrap del Owner (`api_entrypoint.py:220`, `229`, `232`, `233`), así que las
  migraciones corren **antes** de cualquier comprobación del diario y una copia vieja se migraría primero. Lo que
  sigue sin comprobar empíricamente es que un volcado de un esquema antiguo **llegue** a `head` sin intervención.
- Cuánto tarda de verdad un volcado y una restauración con estos tamaños.

Estas tres son trabajo de la fase de planificación, no preguntas para el owner.

## 4.1 Lo que sí medí el 2026-11-19, y condiciona el diseño

| hecho | cómo lo medí | por qué importa |
|---|---|---|
| **`pg_dump` no está en la imagen de `api`** (`which pg_dump` → *not found*); sí está en el servicio `postgres`, versión **16.15**, igual que el servidor | `docker compose exec` en los dos | El volcado no lo puede lanzar `api` como está. O se añade el cliente a la imagen, o lo ejecuta el servicio de base de datos. Es una decisión de ADR |
| **`api` monta `media` en sólo lectura** (`media:/data/media:ro`, `docker-compose.yml:268`); el worker la monta con escritura | lectura del compose | Una restauración de medios **no la puede escribir `api`**. Refuerza que restaurar sea una orden del anfitrión con `api` y `worker` parados |
| **No hay ningún montaje de destino para copias** en el compose | lectura del compose | M25 añade un montaje nuevo en los dos ficheros de compose. El volcado lleva todo el `UserPrivateState` en claro, así que dónde cae es una decisión de seguridad, no de comodidad |
| **Hoy restaurar un volcado antiguo deja el servidor sin arrancar**, por diseño: `verify_journal_against_mirror` rechaza el arranque si el diario va por delante del espejo, con el mensaje «base restaurada de una copia anterior; no se arranca» | lectura de `security_journal/startup.py` | Es la señal **S2** de §8.3 funcionando como fallo cerrado mientras no exista reconciliador. O sea que **la restauración no es una mejora de M25: es lo que hace usable una copia** |
| **La generación del diario no sólo sube con borrados.** `JOURNAL_KINDS` incluye `credential_changed`, `role_changed`, `permissions_changed`, `user_disabled`, `user_enabled` y `owner_transferred` (`security_journal/format.py:47`) | lectura del código | Cualquier cambio de contraseña posterior a la copia basta para que una restauración caiga en el caso anterior. No es un caso raro |
| **El prototipo no dibuja ninguna restauración**: la tarjeta de Almacenamiento tiene el interruptor de copia nocturna, la fila «Última copia» y el botón «Back up now», y nada más. El escritorio no tiene nada de copias | `Melora App.dc.html`, L1318-1327; `grep -i backup` en el de escritorio: sin resultados | Confirma el reparto: **copiar** es función del producto; **restaurar** es una orden del anfitrión |

## 5. Lo que de verdad decide el owner en M25

El contenido de la copia **no** es una pregunta: lo fija ADR-0004 §8.1 (volcado lógico, `/data/media`, los
originales persistentes de `artwork`, la exportación del diario de seguridad, y un manifiesto), con su lista de
exclusiones. Melora es ahí **más ambiciosa que sus referentes**: Jellyfin, Navidrome e Immich respaldan el estado
del servidor y dejan los medios al operador (`docs/research/m25-backup-research.md`).

Quedan **dos** decisiones suyas, y una depende de la otra:

1. **UI-Q66 — ¿quién ejecuta la copia?** Función del servidor Melora, con la pantalla que ya dibuja el prototipo
   («Nightly backup — 03:00, external disk», «Last backup today 03:00», «Back up now»; CAP-115, hoy oculta en el
   cliente), o procedimiento documentado delegado al anfitrión. **De esto cuelgan al menos tres cosas ya
   aparcadas:** si el diario de seguridad puede caducar o compactarse (§8.2 dice que en v1 no, *precisamente*
   porque con backups delegados Melora no sabe cuál es el backup más antiguo), si el marcador `restore-pending`
   (S1) lo pone Melora o el operador a mano como primer paso obligatorio, y si se reabre la opción C de §6.1.
2. **§6.1 — confirmar la opción A**, que el ADR marcaba «pendiente de confirmación del owner» desde la revisión
   del 2026-09-15: el llavero **nunca** viaja con los backups y lo custodia él aparte.

**Las dos quedaron decididas el 2026-11-19**, antes de escribir una línea de especificación: **D-382** (las
gestiona Melora, cierra UI-Q66) y **D-383** (opción A confirmada, la marca de pendiente retirada del ADR).

**Y queda una tercera, que encontré al retirar esas marcas** — con **dos correcciones mías encima**, así que la
dejo escrita como acabó:

- **Está en §8.4, no en §8.7**, que es lo que escribí primero.
- **Sólo la mitad estaba abierta.** La propuesta era revocar todas las sesiones *e* invalidar todas las
  invitaciones pendientes al cerrarse la compuerta. Las **sesiones ya las exigía D-89** desde el 2026-09-15
  («ninguna sesión emitida antes de la restauración sobrevive»), y este ADR las recoge como fase 4 de D-94. Lo
  único sin decidir eran **las invitaciones**, y el owner las confirmó el mismo día: **D-385**.
- Al verificarlo encontré que **las otras dos marcas `[PROPUESTA]` del ADR tampoco estaban abiertas**: la purga de
  invitaciones terminales a los 30 días la decidió **D-92**, y que las cuentas resucitadas por la restauración
  histórica vuelvan desactivadas la decidió **D-93**. Las tres marcas eran obsoletas y están retiradas.

**La lección, que es la misma del llavero:** en este repositorio una marca `[PROPUESTA]` no prueba que algo esté
sin decidir — prueba que **nadie volvió a tocar esa línea** después de decidirlo. Antes de llevarle una pregunta al
owner hay que buscar la ficha D-NN correspondiente.
