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
