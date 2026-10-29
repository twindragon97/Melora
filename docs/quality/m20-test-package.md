# M20 · Paquete de prueba: importar de Spotify

Especificación `docs/specifications/m20-spotify-import.md` (D-280..D-285, ADR-0032). Servidor reconstruido (api y worker
juntos, migraciones 0042 y 0043 aplicadas) y app de escritorio lanzada desde `main`. **Hace falta la app nueva** también
en el móvil (`flutter run`): la app instalada no separa varias canciones pendientes de importación en Descargas.

## Qué cambia para ti

- **Pegar un enlace de Spotify** (en la búsqueda o en Biblioteca → «Import from Spotify»): acepta enlaces de
  **playlist**, **álbum** y **canción**, con o sin `intl-xx/` y `?si=`.
- **Playlist:**
  - vista previa con el nombre, el número de canciones, la casilla «Descargar» y los avisos (mix personalizado,
    canciones locales o episodios que se omiten, «ya la importaste»);
  - al aceptar, la playlist aparece ya con **todas** las canciones en el orden de Spotify; una pantalla de progreso
    tiene «Continue in background»;
  - el servidor busca cada canción en YouTube Music (≈1 por segundo); las que no encuentra salen en su sitio como
    «Not found» y las dudosas como «Needs your pick»; al resolverse una, se anuncia y se resalta;
  - con «Descargar», lo encontrado se descarga como un «Descargar todo»; lo que no cabe en tus cupos queda en espera;
  - el progreso se ve en la cabecera de la playlist y en una tarjeta en Descargas; al terminar, un aviso con «Open
    playlist» y, si hay pendientes, «Needs your pick»;
  - la playlist lleva una marca discreta «Imported from Spotify» (pulsarla copia el enlace) y el mosaico de M28.
- **Álbum:** si está claro cuál es, se guarda en tu Biblioteca y se abre su página; si hay dudas, eliges entre las
  candidatas.
- **Canción:** se busca y te la enseña con sus botones de siempre; si hay varias versiones, «Needs your pick». **No
  descarga nada sola.**
- **Límites:** hasta 20 lecturas de Spotify por minuto entre vista previa, álbum y canción; una importación leyendo y
  cinco sin terminar a la vez.

**Límites conocidos:** los mixes personalizados llegan en su versión genérica (con aviso); «volver a sincronizar»
llega en otro milestone; si Spotify está limitando, un enlace puede dar error de red aunque el servidor termine bien
(reintentar es seguro); las formas del embed de **álbum** y **canción** y de las canciones locales/episodios no están
medidas con grabaciones reales (F0 pendiente): si algo de eso falla, lo verás como «Spotify changed something».

## Medido por mí

- **Servidor:** 4249 pruebas unitarias y de arquitectura; batería de integración completa 1588 en verde y 1 saltada (los dos bloques que coincidieron con otra ejecución, repetidos solos: 419 en verde). Migraciones 0042 y 0043 aplicadas en tu base con tus datos intactos; humo de solo lectura en tu servidor correcto.
- **App:** 3035 pruebas y análisis limpio.
- **Revisión y auditoría:** tres rondas de revisión (servidor y app) y dos auditorías de seguridad más la de SF6, todo
  en PASS al cierre; lo arreglado después se volvió a revisar. Informe: `docs/quality/m20-review-audit.md`; restos en
  `improvements.md` §35.

## Escenarios (móvil y escritorio)

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Pega en la búsqueda el enlace de una playlist pública pequeña (≤ 50) | Se abre la importación con la vista previa: nombre, nº de canciones, casilla «Descargar» |
| **E2** | Acepta **sin** «Descargar» | La playlist aparece en tu Biblioteca con todas las canciones en orden; se van rellenando solas; las dudosas, «Needs your pick»; las que no hay, «Not found» |
| **E3** | Repite con una playlist grande (p. ej. «All Out 80s», 150) **con** «Descargar» y pulsa «Continue in background» | Puedes seguir usando la app; progreso en la cabecera y tarjeta en Descargas; las encontradas se descargan; al terminar, el aviso con «Open playlist» |
| **E4** | En una fila «Needs your pick», elige una versión | La fila pasa a canción normal en su sitio, «Version chosen.»; si importaste con «Descargar», se descarga |
| **E5** | Quita una fila «Not found» y mueve canciones | Responde al instante, el contador de pendientes baja y nada salta al recargar |
| **E6** | Vuelve a pegar el enlace de E1 | Aviso «ya la importaste»: abrirla o importar otra copia |
| **E7** | Pega el enlace de un **álbum** | Se guarda y se abre su página (o eliges entre candidatas) |
| **E8** | Pega el enlace de una **canción** | Te la enseña con sus botones (o «Needs your pick»); no aparece nada en Descargas |
| **E9** | Pega un Daily Mix o Discover Weekly | Aviso de que llega la versión genérica |
| **E10** | (Opcional) Un usuario sin permiso de descarga importa | Puede importar; la casilla «Descargar» sale desactivada |

## Qué necesito de ti

- Para E1–E10: **bien**, o qué viste (pantalla y plataforma).
- Si todo va bien, tu **APROBADO** de M20.
- Cuando puedas, el comando de F0 (grabaciones reales para las pruebas): no bloquea tu prueba, pero cierra lo que
  aún es supuesto en álbum, canción y locales/episodios.
