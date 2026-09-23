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
automated_tests      PASS   (13, MeloraServer, contra PostgreSQL 17.4)
code_review          PENDING
security_review      PENDING
manual_acceptance    PENDING  (docs/specifications/m1-owner-test-package.md)
owner_approval       PENDING
known_issues         1. Dockerfile, docker-compose.yml y el script de roles no
                        se han ejecutado nunca: no hay Docker en la máquina de
                        desarrollo.
                     2. El worker no tiene HEALTHCHECK: M1 no expone un latido
                        consultable desde fuera del proceso.
                     3. AT-5 no existe todavía: no hay módulos de dominio que
                        ejercitar sin cliente HTTP.
```
