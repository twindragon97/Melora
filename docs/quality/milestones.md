# Registro de estado por milestone

Formato de `docs/implementation-plan.md` §14. Una entrada por milestone; se
actualiza al terminarlo y al recibir la respuesta del owner.

---

## M0 — UI/UX completa con mocks

```
status               COMPLETE
automated_tests      PASS   (411, MeloraClient)
code_review          PASS   (hallazgos y cierre en m0-visual-rework.md §7)
security_review      PASS   (m0-visual-rework.md §8)
manual_acceptance    PASS   (owner, 2026-09-23)
owner_approval       APPROVED  (2026-09-23)
known_issues         deuda aceptada: literales de color en desktop_shell.dart
                     y el tamaño de ese fichero (m0-visual-rework.md §7)
```

---

## M1 — Technical Foundation

```
status               READY_FOR_OWNER_TEST
automated_tests      PASS   (16, MeloraServer, contra el PostgreSQL del stack)
code_review          PENDING
security_review      PASS   (10 hallazgos, todos corregidos; dos de gravedad
                             alta: AT-4 no inspeccionaba ninguna ruta real, y
                             `src/melora/data/` estaba fuera del repositorio
                             por una regla de .gitignore)
manual_acceptance    PENDING  (docs/specifications/m1-owner-test-package.md;
                             los siete casos se recorrieron en la máquina de
                             desarrollo, pero el gate es la ejecución del owner
                             en su servidor)
owner_approval       PENDING
known_issues         1. El stack solo se ha probado en Windows con Docker
                        Desktop y contenedores Linux/amd64.
                     2. El worker no tiene HEALTHCHECK: M1 no expone un latido
                        consultable desde fuera del proceso.
                     3. AT-5 no existe todavía: no hay módulos de dominio que
                        ejercitar sin cliente HTTP.
```
