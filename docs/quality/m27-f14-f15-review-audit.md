# M27 · Revisión y auditoría cortas de F14 y F15

Alcance: `git diff 639987f3..e0ae8326 -- MeloraServer`. Fecha: 2026-10-26. Las dos pasadas son de sólo
lectura; las transcribe el orquestador.

## Revisión: PASS

| Pregunta | Resultado |
|---|---|
| ¿Bucle con el llavero roto? | Acotado: cada 2 s una consulta y una lectura de la configuración, sin llamar al proveedor ni descartar la clave. En producción la api no arranca sin llavero |
| ¿Es seguro el respaldo de `fill_if_null`? | Sí: resuelve el llavero antes de `begin()` y en producción no lo usa nadie |
| ¿Saltar la pasada de álbumes? | Aceptable: F10 sigue cubriendo los álbumes de cada pista que se rellena |
| ¿Discriminan las pruebas? | Sí, salvo la media prueba de R3 |

Hallazgos bajos, sin arreglo por ahora:
- **R1.** El aviso del llavero sale una vez por proceso y no se rearma. Así lo dice el docstring.
- **R2.** El parámetro opcional `keyring` no tiene ningún llamador en producción.
- **R3.** La mitad «el bucle arranca» de la prueba de la pasada de álbumes pasaría también con el código
  anterior.

## Auditoría: PASS

- **Registros.** Sólo se registra el nombre del tipo de error. Los mensajes del llavero nunca contienen
  bytes de clave, y la causa encadenada se descarta.
- **Leer el llavero roto en cada vuelta.** Es barato y no tiene efectos secundarios. Un fichero que falta
  da error en lugar de generar una clave nueva, y nunca se escribe ningún fichero.
- **F14.** Un cliente no puede hacer que un id real parezca v8. Los ids reales los genera el servidor
  (uuid4) y los virtuales son HMAC del servidor.
- **Fuera del alcance de F14 y F15.** Las rutas de petición reintentan cargar el llavero en cada petición
  cuando está roto. Ya pasaba antes de este cambio.
