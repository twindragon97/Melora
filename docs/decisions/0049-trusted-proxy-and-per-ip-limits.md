# ADR-0049: Proxy de confianza declarado e IP real para los límites por IP

- Status: Accepted (2026-12-04, D-435)
- Date: 2026-12-04
- Relacionado: D-109, D-433.5, ADR-0011 §2.3, ADR-0039 §4, ADR-0006 §13.

## Context
`api` arranca con `proxy_headers=False` (`api_entrypoint.py:197`). Los límites por IP ya existen, en memoria del
proceso: `interfaces/http/rate_limit.py`, ADR-0011 §2.3, con los cupos de ADR-0039 para `preview`, `register`, el canje
de reset y `/invite/`. Esos límites leen `scope["client"]`. Por eso, detrás de un proxy o un túnel, todas las
peticiones cuentan como una sola IP y los límites pasan a ser globales (ADR-0039 §4, en la tabla de riesgos,
pendiente de M26).

D-433.5 fija tres condiciones:
- una variable opcional para declarar el proxy;
- con ella, IP real y límites por IP; sin ella, todo como hoy;
- la IP **no** se guarda en las sesiones.

## Options considered
1. Usar `proxy_headers=True` de Uvicorn, con `forwarded_allow_ips` tomado de la variable.
2. Un middleware propio que valida el origen contra la lista y reescribe `scope["client"]`.
3. Confiar siempre en `X-Forwarded-For`.

## Decision
- **Variable.** `MELORA_TRUSTED_PROXIES` admite una lista de IP o CIDR separadas por comas.
  - Vacía o ausente: el comportamiento de hoy.
  - Inválida: error de configuración que la nombra, antes de migrar.
  - El CIDR es necesario porque, dentro de una red de Docker, la IP del proxy no es fija.
- **Mecanismo.**
  - Se usa la opción 1 sólo si se comprueba, en las fuentes de la versión de Uvicorn instalada, que cumple las dos
    condiciones:
    - admite CIDR;
    - toma la IP más a la derecha de `X-Forwarded-For` que no pertenezca a la lista.
  - Si falla cualquiera de las dos, se usa la opción 2.
  - En ambos casos se reescribe `scope["client"]`, y así el limitador existente recibe la IP real sin cambiar su
    contrato.
- **Persistencia.** Los límites siguen en memoria. La IP no se escribe en ninguna tabla, ni en sesiones ni en
  auditoría. Guardar contadores en la base sería guardar la IP, en contra de D-433.5.
- **Revisión pendiente.** Se revisan con la IP real las exenciones de ADR-0039 (N2), y se cierra la revisión que
  ADR-0039 §4 dejó para M26.

## Rationale
- La opción 3 deja que cualquier cliente falsifique su IP. Es el motivo de `proxy_headers=False` (revisión de seguridad
  de M2).
- Una variable explícita mantiene esa garantía: sólo se cree a quien el operador declara.

## Consequences
### Positive
- Los límites por IP funcionan detrás de un túnel.
- No se persiste ningún dato personal nuevo.

### Negative / trade-offs
- Si la variable está mal puesta (una red demasiado amplia), se puede falsificar la IP. `PARAMETERS.md` lo advierte.
- Un reinicio vacía los contadores, como hoy.
- Con varias réplicas de `api`, cada una contaría por su lado. Hoy no hay réplicas.

## Validation / revisit trigger
- Que haya más de un proceso `api`.
- Que el owner pida ver la IP de las sesiones. Eso requeriría enmendar D-28 y ADR-0006 §13.
