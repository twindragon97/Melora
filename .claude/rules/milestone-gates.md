# Puertas de cierre de un milestone

Regla estricta pedida por el owner el **2026-10-13**:

> *«antes de darme el paquete de pruebas y pedirme el aprobado debes de pasar
> por todo el workflow»*

## La regla

**No se entrega un paquete de prueba al owner, ni se le pide el APROBADO,
hasta que el milestone ha pasado por el workflow completo:**

`discover -> clarify -> plan -> implement -> test -> review -> security -> document`

`review` y `security` son **requisito previo** al paquete de prueba, no trabajo
posterior. Si una de las dos encuentra algo, se arregla **antes** de que el
owner toque la aplicación.

## Y lo que esta regla arregla de verdad: el re-cierre

El paquete de prueba existe para que el owner encuentre lo que las pruebas no
ven, así que **va a encontrar cosas**. Cuando las arregle:

**Todo código escrito después de la revisión vuelve a pasar por revisión y
auditoría antes del APROBADO.** No vale «ya se revisó el milestone»: lo que se
revisó es otro árbol.

El alcance del re-cierre es sólo el diff nuevo, no el milestone entero, así que
es barato. Lo que no es aceptable es que el owner apruebe código que nadie
revisó.

## Por qué, medido

- **M18 (2026-10-13):** le pedí el APROBADO **sin revisión ni auditoría**, las
  dos saltadas enteras. Él lo notó solo —*«si no te queda nada mas por hacer
  como la auditoria de seguridad o algo del estilo»*— y acertó.
- **M17 (2026-10-12):** el orden inicial **sí** estuvo bien (auditoría cerrada
  a las 15:45, paquete a las 15:54). Pero el owner encontró tres defectos y los
  cuatro commits que los arreglaron (`ac0be07`, `346afc1`, `56c788c`,
  `b711f34`, entre las 18:48 y las 19:55) **nunca se revisaron** antes del
  APROBADO de las 20:06. O sea que el código que aprobó no era el código
  revisado.

Los dos fallos tienen la misma forma: **el gate se da por cumplido por haberlo
cumplido una vez**, no por cumplirlo sobre el árbol que se entrega.

## Cómo se cumple en la práctica

`code-reviewer` y `security-auditor` son **read-only**, así que van en paralelo
entre sí y pueden solaparse con cualquier otra cosa. No hay excusa de coste:
el diff de un milestone se revisa en un par de encargos acotados.

Antes de escribir el paquete de prueba, comprobar que existe:
1. Informe de revisión sobre **el diff que se entrega**.
2. Informe de auditoría sobre **el mismo diff**.
3. Los hallazgos de ambos, cerrados o anotados con decisión explícita.

Relacionado: `.claude/rules/agent-boundaries.md` (presupuesto de turnos: una
pieza por encargo), `docs/roadmap.md` (gates).
