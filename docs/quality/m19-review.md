# M19 · Revisión y auditoría del código

Registro de los informes de `code-reviewer` y `security-auditor` sobre el código de M19
(el diseño está en `m19-design-review.md`). Cada entrada dice sobre qué diff se hizo, el
veredicto y qué se decidió con cada hallazgo. Por `.claude/rules/milestone-gates.md`, todo
código escrito después de una entrada vuelve a pasar por revisión y auditoría.

## R1 · 0033 + 0034 (2026-10-21)

**Diff:** `aa38499` (0033) y `df0f525` (0034). **Revisión: PASS**, sin bloqueantes ni
importantes. **Auditoría: PASS**, sin escalada de privilegios confirmada.

| id | origen | hallazgo | decisión |
|---|---|---|---|
| A-H3 | auditoría (baja) | `LISTEN` no tiene control de privilegios: `melora_worker` podía escuchar `melora_downloads` y aprender, por el uuid del payload, quién pidió cada job | **Arreglado**: payload vacío y la API compara versiones de los conectados (ADR-0027, enmienda del 2026-10-21) |
| A-H2 | auditoría (baja/media) | cualquier rol puede fijar el memo `melora.dv_lock` y saltarse la clave 10 | **Arreglado**: la clave 10 se pide siempre. El memo por usuario se queda (aceptado: sólo retrasa ≤ 30 s a ese usuario y exige un rol interno comprometido) |
| A-H1 | auditoría (media, condicionada) | un rol interno comprometido puede retener la clave 10 y abortar todos los `COMMIT` de descargas | Límite aceptado; `improvements.md` §28.1 (exige `ALTER ROLE` y medir antes) |
| A-H4 / R-m2 | ambos (baja) | reasignar el dueño de una fila sólo avisa al nuevo | Sin camino hoy; `improvements.md` §28.3 |
| A-nota | auditoría | borrar la fila del contador de un usuario vivo le apaga el tiempo real | Sólo se borra al eliminar la cuenta (`identity/user_deletion.py`); `improvements.md` §28.4 |
| R-m1 | revisión | terminales escritos a mano en 0034 | `improvements.md` §28.2 |
| R-m3 | revisión | avisa aunque el `UPDATE` no toque fila | **Arreglado** con A-H3 (`IF FOUND`) |
| R-m4 | revisión | los memos por usuario se acumulan en la sesión (hasta nº de usuarios) | Aceptado, no es defecto |
| R-gaps | revisión | sin prueba: `paused` al terminar, `fulfilled` nunca, item cuyo lote se borra en cascada, INSERT de job sin solicitante | Pieza S1b-IT parte D |

## R2 · S2a + S2b (2026-10-21)

**Diff:** commits «M19 S2a» y «M19 S2b» (`versioned_read`, `service.py`, `bulk_reader.py`,
rutas de descargas y lotes). **Revisión: PASS**, sin bloqueantes ni importantes. Cliente
instalado de M14 comprobado compatible (`/{id}` de lotes ya era `{"bulk": …}`).

| id | hallazgo | decisión |
|---|---|---|
| R2-m1 | el docstring de `versioned_read` no avisa de que dentro no cabe E/S externa ni `FOR SHARE` (la transacción es `READ ONLY`) | Se añade antes de S3 |
| R2-m2 | el comentario dice «versión ≤ estado»; con `REPEATABLE READ` son de la misma foto | Se corrige con R2-m1 |
| R2-m3 | la prueba de `versioned_read` sólo afirma `version >= 0` | Se refuerza en S2-IT |
| R2-m4 | cada GET paga ~3 idas y vueltas más | Aceptado |

Auditoría de S2a + S2b: pendiente.
