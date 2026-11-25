---
paths:
  - "MeloraClient/**"
---

# MeloraClient rules

- Flutter only unless an ADR explicitly changes this requirement.
- One app/codebase; distinct mobile and desktop presentation shells are expected.
- Source visual truth is in the two design HTML files and the approved discovery artifacts.
- Do not add backend/network production behavior during the prop/mock phase.
- Keep platform/layout selection centralized and testable.
- Prefer reusable design tokens/components without flattening intentional mobile/desktop differences.

## `dart format` sobre el repositorio: no (2026-10-14)

Medido con Dart 3.11.5: `dart format lib test` reformatearía **43 ficheros ya
comitados**, porque el árbol se formateó con un estilo anterior del propio
`dart format`. No lo causa ningún cambio nuestro.

Así que **formatear solo lo que uno ha escrito**, nunca el subtree entero: un
agente que corre `dart format` sobre `lib`/`test` deja un diff de decenas de
ficheros que parece trabajo suyo y no lo es. Esta sesión ya costó restaurar un
fichero de prueba a mano por eso.

Reformatear el árbol entero de una vez es una decisión del owner, no un efecto
colateral de un encargo.

### «Sólo los tuyos» no basta: hay que nombrar `app_strings.dart` (2026-11-25, M25 P8)

La regla de arriba existe desde M0 y **el 2026-11-25 la incumplieron tres
agentes el mismo día**, los tres sobre el **mismo fichero**:
`lib/ui/strings/app_strings.dart`. Ninguno rompió nada —los tres lo
deshicieron a mano con Edit, y lo verifiqué con `git diff --numstat`: cero
líneas borradas en los tres casos—, pero el patrón es demasiado limpio para
ser descuido.

**El mecanismo, que es lo que la regla no cubría:** el encargo dice «formatea
sólo los ficheros que tú hayas escrito», y un agente que **añade** noventa
líneas de cadenas a un fichero de miles lo cuenta como suyo. No le falta
razón en lo literal; lo que falla es la frase.

Así que los encargos de cliente dicen la regla **por el fichero**, no por la
autoría:

> `dart format` **sólo sobre ficheros que hayas creado tú**. **Añadir líneas a
> un fichero existente NO lo hace tuyo** — y en particular
> `lib/ui/strings/app_strings.dart`, que toca casi toda pieza de cliente, **no
> se formatea nunca**.

Corolario para el orquestador: **verificar con `git diff --numstat` que el
fichero compartido sale con 0 líneas borradas** antes de comitar una pieza de
cliente. Es una comprobación de un comando y ha hecho falta tres veces en un
día.
