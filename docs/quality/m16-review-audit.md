# M16 · Revisión y auditoría

Pasadas de sólo lectura sobre `git diff 4fd5ed64..HEAD`, 2026-10-28.

| Pasada | Alcance | Veredicto |
|---|---|---|
| Revisión servidor | S1, S2, T1, S3, T2 | PASS (sólo bajos) |
| Revisión cliente | C1, C2, C4, C3 | PASS con cambios (M1-M3, B1-B6) |
| Auditoría | todo el diff | PASS, sin altos ni medios |
| Re-revisión (y seguridad) | `736848c`, `5eb447f` | PASS |

Arreglado: defensa en profundidad del progreso en pausa en el hub y medida del disco fuera del bucle (`736848c`); M2,
M3, B1, B2, B4 (D-272) y B5 (`5eb447f`). Decidido por el owner: M1 → avisos sólo con tiempo real (D-274). Aceptado y
documentado (spec §5): una descarga suelta que acaba mientras un lote está en curso no avisa.

Restos de bajo riesgo en `docs/improvements.md` §33.
