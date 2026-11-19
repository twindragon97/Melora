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

De ahí dos cosas que el owner tiene que decidir sabiendo esto:

1. **Una copia de la base SIN esos 45 bytes es una copia parcialmente inútil**, y de forma irreversible para los
   tombstones. No es un detalle de implementación: cambia qué significa «hemos hecho copia de seguridad».
2. **Una copia CON esos 45 bytes es una copia que contiene la llave de todo.** Pasa a ser material sensible:
   dónde se guarda y quién puede leerla deja de ser una pregunta de comodidad.

No propongo todavía cómo resolverlo: eso es parte de lo que el owner decide, y quiero la investigación delante.

## 3. Dos cosas medidas que afectan al cómo

- **`pgdata` contiene también `melora_ci`**, la base de pruebas. Una copia a nivel de volumen se la llevaría
  entera; un volcado lógico de `melora` sola, no. Es una diferencia real de tamaño y de limpieza.
- **El diario de instancia es append-only y tiene un checkpoint en otro volumen** (`instance/journal.jsonl` y
  `keyring/journal.checkpoint`). O sea que esos dos ficheros son **consistentes entre sí**: copiarlos en momentos
  distintos puede dejar una pareja incoherente.

## 4. Lo que todavía NO está medido

- Si el journal tolera que el checkpoint sea más antiguo que el diario (o al revés), y qué hace al arrancar.
- Qué pasa al restaurar una base cuyo `alembic_version` sea **más viejo** que el código de la imagen: el arranque
  aplica migraciones solo hacia delante (D-379), así que una copia vieja probablemente se migre sola — pero eso
  hay que **comprobarlo**, no suponerlo.
- Cuánto tarda de verdad un volcado y una restauración con estos tamaños.

Estas tres son trabajo de la fase de planificación, no preguntas para el owner.
