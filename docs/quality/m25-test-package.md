# M25 · Paquete de prueba: copias de seguridad y restauración

Ficha `docs/specifications/m25-p9-plan.md`. **Sólo cambia el servidor.** Medido: `git diff 273386a3..HEAD -- MeloraClient`
no devuelve nada, así que **la app no cambia ni una línea** y no hace falta recompilarla ni reinstalarla.

Eso define la prueba: lo que tienes que ver es que **nada cambia** al usar Melora como siempre. Lo que M25 añade son
tres órdenes de consola que sólo se usan cuando una instancia **ya está rota**, y ésas no se ejercitan sobre tus datos.

## Tu parte, que es lo único que no puedo hacer yo

Hay **trece migraciones** pendientes (`0075` → `0087`). Tu base está en `0074`. No hace falta aplicarlas a mano: `api`
ejecuta `upgrade head` al arrancar (`api_entrypoint.py:294`), así que **las trece van solas en una sola tanda**.

Lo que **sí** importa: `api` y `worker` se reconstruyen **juntos**, porque el servidor se hornea en la imagen y las dos
comparten código. Reconstruir sólo una deja la otra con el código viejo contra la base nueva.

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
```

```powershell
docker compose build api worker
```

```powershell
docker compose up -d
```

Y después mira el registro de `api`, que es donde se ve si las trece pasaron:

```powershell
docker compose logs api --tail 80
```

**Si eso falla, para y dímelo.** Trece migraciones en una tanda es la parte con más riesgo de todo el milestone, y no
hay nada que ganar siguiendo con la app si la base quedó a medias.

## Qué cambia para ti usando la app

**Nada.** Si notas cualquier diferencia respecto a ayer, es un defecto.

Recorre lo de siempre un rato: entrar, Home, buscar, una página de álbum y una de artista, la biblioteca, una playlist,
reproducir, la cola, el historial, Downloads. En móvil y en escritorio.

## Las tres órdenes nuevas, y por qué no te pido que las pruebes

Son para desatascar una instancia cuyo diario de seguridad se ha perdido. Todas exigen `api` y `worker` **parados**,
y dos de ellas **resucitan cuentas borradas** a propósito, desactivadas y sin sesiones, porque los borrados posteriores
a la copia son incognoscibles.

| orden | para qué |
|---|---|
| `melora restore-historical --ignore-tombstones` | restaurar cuentas de una copia antigua aunque un borrado posterior las tape |
| `melora journal rebuild-from-db` | rehacer el diario perdido desde su espejo en la base |
| `melora journal import-from-backup` | importar la exportación del diario que viaja en una copia |

Lo único que puedes hacer sin riesgo, si tienes curiosidad, es leer sus ayudas:

```powershell
docker compose run --rm api melora journal rebuild-from-db --help
```

**No las ejercites sobre tu instancia.** Si alguna vez te hace falta una de verdad, la recorremos juntos.

## Medido por mí, sobre este árbol exacto (`33860acd`)

Con la línea de resumen leída en los dos casos, que es la única señal que no miente:

- **Unidad + arquitectura:** `9196 passed, 30 skipped` (3:43).
- **Integración completa, corrida sola:** `3396 passed, 1 skipped` (2:00:47).
- **App:** sin cambios, así que sin medir de nuevo.

**Lo que no está probado:** tu instancia real con tus datos y tus trece migraciones. Eso es este paquete.

## Revisión y auditoría

Las dos puertas pasaron sobre el diff que se entrega, y se re-cerraron tras los arreglos, que es la regla de
`milestone-gates.md`. **Séptima y última ronda: PASS las dos**, con hallazgos sólo no bloqueantes.

Lo que queda abierto, cada cosa con su motivo, está en `docs/improvements.md` §105 y §110-§114. Nada de eso bloquea.

## Dos decisiones que son tuyas y no mías

1. **Endurecer o no la compuerta de arranque** (ADR-0044 decisión 8). Cambia si tu servidor arranca en un caso que hoy
   tolera, así que la decides tú.
2. **Revisar si se sigue tolerando un punto de control ausente o inverificable.** Se toleraba porque no había forma de
   desatascar una instancia; ahora sí la hay, así que el motivo original se ha debilitado.

Te las planteo con opciones explicadas cuando me digas, no van en este paquete.
