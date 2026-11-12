# ADR-0042: Estado de proveedores, comprobación bajo demanda y cifras de la instancia (M24b)

- Status: Accepted (D-357, D-358, D-359, D-360; 2026-11-12).
- Date: 2026-11-12
- Enmienda: decisión de M16 Q4 (los recuentos y el disco de la instancia eran solo de admin). Lo que no se menciona sigue
  vigente.
- Origen: inventario `docs/discovery/m24b-inventory.md`; especificación `docs/specifications/m24b-instance.md` (su
  Anexo A es el borrador de este ADR); maquetas `docs/design/m24b-mobile.html` y `docs/design/m24b-desktop.html`.

## Context

- Las credenciales de Last.fm de la instancia siguen en el entorno (D-357.2). YouTube Music y Spotify import no usan
  credenciales (D-29, D-40).
- El admin necesita saber si una integración funciona sin leer los logs del servidor.
- La tarjeta del servidor del perfil mostraba cifras de maqueta. El owner decide que las cifras reales las vea cualquier
  usuario (D-357.3) y que haya una versión de producto (D-359.1).

## Decision

1. **Estado de cada proveedor.** Sale de datos que ya existen:
   - el freno del planificador;
   - los fallos clasificados de los jobs y de las importaciones (sin `transient` ni `unavailable` sueltos, D-359.6);
   - la puerta de Last.fm;
   - el recuento de vínculos en `auth_error`, sin nombres.

   No hay sondeo periódico (D-358.1). El chip lo calcula el cliente a partir de esos hechos.
2. **«Test» bajo demanda** (`POST /api/v1/admin/providers/{id}/test`, permiso `server.maintenance.run`):
   - hace una llamada mínima de lectura por proveedor;
   - como mucho, un Test por proveedor cada 60 s en toda la instancia (`429` con `retry_after_s`);
   - respeta el freno y la puerta;
   - el de Last.fm escribe en la puerta (ADR-0034, D-359.5):
     - 10 y 26 paran;
     - 29 abre el disyuntor;
     - 13 se trata como la sonda del worker (DM-13, `record_signature_stop`), no como una llamada cualquiera, que lo
       ignoraría suelto. `auth.getToken` sin sesión solo firma la clave y el secreto, así que un 13 ahí confirma que el
       secreto está mal, y la parada dura hasta el siguiente arranque.

     Un éxito no levanta una parada vigente;
   - no se guarda ni se audita: queda en el log estructurado (D-359.3, D-359.7);
   - no prueba la extracción de audio de YouTube;
   - el cliente lo desactiva, diciendo el motivo, cuando no se puede probar (D-360.2).
3. **Cifras de la instancia** (`GET /api/v1/server/stats`, cualquier sesión):
   - la versión de producto, los recuentos de pistas con audio disponible y de sus álbumes, y el disco libre y total;
   - solo agregados de la instancia, sin usuarios ni fechas;
   - no se empuja en vivo.
   - `/api/v1/admin/status/storage` sigue siendo de admin.
4. **Versión de producto.** Es semántica, va en `[project] version` de `MeloraServer/pyproject.toml` y se lee con
   `importlib.metadata`. Se sube a mano al cerrar cada milestone. No se publica en el handshake, que responde sin sesión,
   para no dar la versión exacta a quien solo alcanza el puerto.

## Consequences

- Sin tablas nuevas. La migración 0069 añade solo grants de lectura para que `api` pueda leer lo que hoy solo lee el
  worker (ver la especificación §2.6).
- Las credenciales siguen sin pasar por la API: ninguna respuesta devuelve claves, tokens ni `failure_reason`.
- Un oyente ve el tamaño de la biblioteca compartida. Es lo aceptado en D-357.3.
- **Supuesto de despliegue:** `api` corre como un solo proceso de uvicorn (`api_entrypoint.py`, sin `workers`). El
  limitador del Test vive en su memoria y se reinicia con cada arranque. Si algún día hay `workers > 1` o varias
  réplicas, el límite pasa a ser por proceso y hay que llevarlo a la base (por ejemplo, `pg_try_advisory_lock` por
  proveedor).
- `/admin/providers` deja ver a un admin cuándo fue la última importación de Spotify de la instancia, sin quién. Es
  aceptable mientras `server.status.read` sea solo de administración.
