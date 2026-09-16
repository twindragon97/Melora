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
