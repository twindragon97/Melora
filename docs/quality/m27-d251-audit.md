# M27 · Auditoría de D-251 (F10, S-sw1, S-sw2, S-sw3)

Alcance: `git diff 19ebd12f..HEAD -- MeloraServer`, auditado el 2026-10-26. Es de sólo lectura; la transcribe
el orquestador.

**Veredicto: PASS.** No hay vulnerabilidades confirmadas.

| # | Comprobación | Resultado |
|---|---|---|
| 1 | Filas por usuario / fuga entre usuarios | PASS. Ninguna SQL nueva usa `user_id`: se rellena por el `id` propio y sólo si es NULL. El relleno no emite NOTIFY, y el hub sólo entrega a la sesión interesada. La fila de B sólo se escribe al procesar la de B, así que B no puede saber cuándo se le sirvió algo a A |
| 2a | Volumen saliente y abuso | PASS. Un único bucle a 1 llamada cada 2 s para los dos carriles. El barrido corre una vez por proceso. Un usuario sólo consigue alargarlo, no multiplicar el tráfico |
| 2b | Freno de 600 s | PASS. Se comprueba antes de `peek` y del barrido; con un 429 la clave se queda en su carril y el freno detiene los dos |
| 3 | Inyección SQL | PASS. Texto fijo, tablas sacadas de diccionarios por enum y parámetros ligados |
| 4 | Permisos | PASS. Sólo escribe `artwork_id`, con los permisos de 0039. Las lecturas nuevas usan permisos de 0011 y 0030, y están probadas con `melora_app` |
| 5 | Registros | PASS. Sólo se registran el tipo, la clase de excepción y el recuento |

**Hipótesis bajas o informativas, anotadas en `improvements.md` §30:**
- **H1:** el barrido y `lookup` usan predicados distintos para artistas. Si no coinciden, el barrido avanza a
  velocidad de base de datos, sin llamadas al proveedor; siempre termina.
- **H2:** filas de usuarios distintos con el mismo `browse_id` cuestan una llamada cada una, pero al ritmo
  global.
- **H3:** la exposición temporal que ya tenía el catálogo llega ahora a los álbumes a través de F10. El
  barrido la reduce.
- **H4:** la pasada de álbumes es un único `UPDATE` sobre toda la tabla. Hay que vigilar el bloqueo en
  catálogos grandes.
