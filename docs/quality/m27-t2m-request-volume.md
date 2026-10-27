# M27 · T2m: volumen de peticiones de bytes de carátulas

Medido el 2026-10-27 con los registros de la api, después de reconstruir para el paquete 3. El owner
recorrió Home, la página de artista abierta desde la búsqueda, el álbum, el género, etc. con el cliente de
Windows de *release*.

| Medida | Valor |
|---|---|
| Peticiones a `GET /api/v1/media/artwork/…` en la sesión | 129 |
| Respuestas | 102 × `200`, 27 × `404` (pendiente, aún descargando), **0 × `429`** |
| Pico por minuto | **91** (10:46) |
| Límite de la ruta | 600/min por sesión, 1200/min por usuario |

**Conclusión:** una navegación normal, incluida la primera visita a páginas con carátulas que aún no estaban
en el servidor, se queda en ~15 % del límite por sesión y no recibe ningún `429`.

Es una sola sesión de un solo usuario sobre una biblioteca pequeña. El análisis estático de
`m27-reaudit.md` (hacen falta unas 200 portadas nunca vistas en un minuto para acercarse al tope) sigue
siendo la referencia para bibliotecas grandes.

Los registros sólo cubren desde el último reinicio de la api, así que no incluyen las pruebas de los
paquetes 1 y 2.
