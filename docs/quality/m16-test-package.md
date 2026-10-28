# M16 · Paquete de prueba: progreso de descargas

Especificación `docs/specifications/m16-progress.md` (D-271..D-274). Servidor reconstruido (api y worker juntos) y app
de escritorio lanzada desde `main`. Para el móvil, `flutter run` como siempre.

## Qué cambia para ti

- **Velocidad y tiempo restante reales** en cada canción que se descarga («3.2 MB/s · ETA 4s»). Si una descarga deja de
  avanzar 5 s, pasan a «—». Durante la conversión final (tras los bytes) no salen.
- **Escritorio, Descargas:**
  - tarjeta **Speed** con la suma de tus descargas en curso, o «—»;
  - tarjeta **Server free space** solo si eres Owner o Admin, actualizada cada 30 s;
  - **Failed** pasa a quinta tarjeta;
  - la barra solo en las canciones que se descargan.
  - Cada fila mantiene su velocidad y tiempo restante (D-273).
- **Avisos al terminar:**
  - una canción suelta: «On your server · título»;
  - un «Descargar todo»: un solo aviso, «On your server · lista», o «10 of 12 on your server · lista» si alguna falló;
  - sin aviso si cancelas, al abrir la app o al reconectar.
- **Progreso de un lote:** los contadores del recuadro, como en tu diseño.

**Límites conocidos:**
- Los avisos solo salen con la conexión en tiempo real (D-274).
- Una canción suelta que termina mientras hay un «Descargar todo» en curso no avisa: la app no la distingue de las del
  lote.

## Medido por mí

- Servidor: 3957 pruebas unitarias y de arquitectura; batería de integración completa 1527 en verde y 1 saltada (contando
  el arreglo de una prueba que armaba el aviso sin la clave nueva), y las de tiempo real repetidas con el código final.
- App: 2796 pruebas y análisis limpio.
- En tu servidor reconstruido: la ruta de espacio libre responde para el Owner (≈992 GB libres de ≈1081 GB).
- Revisión de servidor y de app, auditoría de seguridad y re-revisión de los arreglos: todas en PASS. Informe en
  `docs/quality/m16-review-audit.md`; restos en `improvements.md` §33.

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Móvil: descarga una canción | Barra con «x MB / y MB · velocidad · ETA» que avanza; al acabar, aviso «On your server · título» |
| **E2** | Escritorio: descarga una canción y mira Descargas | Barra solo en esa fila, con velocidad y ETA; tarjeta Speed con su velocidad |
| **E3** | Escritorio: con varias descargas a la vez | Speed suma las tuyas; las en cola o fallidas sin barra |
| **E4** | Escritorio (como Owner): Descargas | Tarjeta «Server free space» con el espacio libre (≈992 GB) |
| **E5** | «Descargar todo» de un álbum | Los contadores del recuadro van cambiando; al terminar, un solo aviso «On your server · álbum» |
| **E6** | Pausa tus descargas | Velocidad y ETA pasan a «—»; Speed «—» |
| **E7** | Cancela un «Descargar todo» a medias | Ningún aviso de lote |
| **E8** | (Opcional) Usuario no administrador | No ve la tarjeta de espacio libre |

## Qué necesito de ti

- Para E1–E8: **bien**, o qué viste (pantalla y plataforma).
- Si todo va bien, tu **APROBADO** de M16.
