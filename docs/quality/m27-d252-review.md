# M27 · Revisión de la implementación de D-252

`git diff 4dc16422..HEAD -- MeloraServer MeloraClient`, revisado el 2026-10-26. Revisión de sólo lectura,
transcrita por el orquestador.

**Veredicto: PASS con una media (R1).** R1 es una regresión de la espera acotada, no un fallo de
corrección ni de aislamiento. Conviene arreglarla antes del paquete de prueba.

| # | Sev. | Dónde | Problema | Arreglo |
|---|---|---|---|---|
| R1 | **Media** | `artwork_wait.py:101-110` (`_candidates`), consumido en `:90-97` | Un V es `pending` sin BlurHash, así que ocupa uno de los 24 huecos de la espera y luego se descarta por no tener fuente. En una página llena de filas sin carátula, los V pueden dejar fuera a las pendientes reales. Antes eran `None` y no ocupaban hueco | Saltar `is_virtual_artwork_id` **antes** del recorte, con su prueba: 24 V y 1 real, la real sigue siendo candidata |
| R2 | Baja | `artwork_backfill.py:283`, `:323` | El llavero se pide dentro de la transacción, después de llamar al proveedor. Con el llavero mal configurado, el relleno no rellena nada y asienta cada entidad sin avisar. La pasada de álbumes antes no lo necesitaba | Resolverlo antes de `engine.begin()` o antes de llamar al proveedor, con su propio aviso |
| R3 | Baja | `artwork_refs.py:331`, `:316` | A los álbumes se les acuña V, pero ningún álbum se encola: sólo lo rellenan F10 o el arranque. Lo mismo vale para `track.album` cuando la pista ya tiene carátula | Ampliar la excepción M2 de la spec: «el V de un álbum sólo se rellena por F10 o al arrancar» |
| R4 | Baja | `artwork_refs.py:398-400`, `listener.py:307-337` | El `LIMIT` va antes del filtro de interés y sin orden. Acotado: decenas de alias por R | Aceptarlo |
| R5 | Baja | `listener.py:285` | Lote más alias puede llegar a 2×5000 | Aceptarlo, o topar la suma |
| R6 | Baja/Info | `artwork_backfill.py:319-330` | La pasada de álbumes es una transacción con N inserciones y NOTIFY. Por encima de 5000 avisos se descartan con la etiqueta engañosa «invalid»; al arrancar no hay interés en memoria, así que nadie pierde nada | Aceptarlo; opcional, agrupar las inserciones |
| R7 | Baja (proceso) | mensajes de commit | Sólo T-live documenta su rojo. Los agentes de S-live1a/1b/2/3 sí lo vieron, y el orquestador repitió el de S-live1a | — |
| R8 | Baja (doc) | `m27-backfill-live.md:325-330` | La tabla de §3 sigue marcando como pendientes piezas ya hechas | Actualizar los estados |
| R9 | Info | caché del cliente | V y R son ids distintos, así que la misma imagen puede quedar dos veces en caché | Aceptarlo |

**Comprobado:**

- **Diseño:** H1, H2, M2, M3, L1 y L4, y C1, C2 y C3 están en el código, con su fichero y línea.
- **Flujo completo:** está intacto. El único relleno que no crea alias es S-bf1, que ya estaba aceptado.
  - Un V servido antes de un reinicio se vuelve a anotar al reabrir el canal.
- **Transacciones:** el NOTIFY sólo sale al hacer commit, y sólo si el alias es nuevo.
- **Errores:**
  - No puede haber violación de FK en el alias.
  - Un error de datos asienta una vez, sin bucle.
  - El único hueco es R2.
- **Cliente:** el parser, la regex de la caché y la fusión del almacén aceptan un v8 sin cambios.
- **Aislamiento entre usuarios:** no hay fuga.
