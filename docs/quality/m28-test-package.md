# M28 · Paquete de prueba: mosaicos de playlist

Especificación `docs/specifications/m28-mosaics.md` (D-277, D-278). Servidor reconstruido (api y worker juntos) y app de
escritorio lanzada desde `main`. Para el móvil, `flutter run` como siempre.

## Qué cambia para ti

- **Portada de playlist en mosaico.**
  - Con canciones de **4 álbumes distintos** o más, la portada es un **2×2** con las 4 primeras carátulas distintas, en
    el orden de la playlist y sin separación.
  - Con **1 a 3** carátulas distintas, sale **una sola**, la de la primera canción.
  - **Vacía** o sin carátulas: el degradado con iniciales de siempre.
- **Dónde se ve:**
  - cabecera de la playlist;
  - Library (móvil y escritorio) y la barra lateral;
  - Home: tus playlists, accesos rápidos y «Recently played»;
  - la hoja «Añadir a playlist».
- **Se actualiza sola** al añadir, quitar o mover canciones, sin reiniciar. Si cambias la playlist desde otro
  dispositivo, se ve en la siguiente recarga.
- Liked Songs y los mixes, **iguales** que antes.
- **Ojo:** tus dos playlists (Windows1 y Android) tienen hoy **una** carátula distinta cada una. Para ver el 2×2 hay
  que añadir canciones de 4 álbumes distintos a una playlist.

## Medido por mí

- **Servidor:**
  - 3987 pruebas unitarias y de arquitectura;
  - la batería de integración completa: 1535 en verde y 1 saltada;
  - resolver 200 playlists × 50 canciones tarda 166 ms.
- **App:** 2844 pruebas y análisis limpio.
- **En tu servidor reconstruido** (sólo lecturas):
  - tus dos playlists devuelven su carátula en la lista y en el detalle;
  - la imagen se sirve (`image/webp`).
- **Revisión y auditoría de servidor y de app:** PASS. Los arreglos posteriores se re-revisaron, también en PASS.
  - Informe: `docs/quality/m28-review-audit.md`.
  - Restos: `improvements.md` §34.

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Añade a una playlist canciones de 4 álbumes distintos (o más) | 2×2 sin separación en la cabecera, Library, barra lateral (escritorio), Home y la hoja «Añadir a playlist»; mismo redondeo que antes |
| **E2** | En Home, mira esa playlist en «Your playlists» | El título se sigue leyendo encima del mosaico |
| **E3** | Una playlist con 4 canciones del mismo álbum, o con 2-3 álbumes | Una sola portada, la de la primera canción |
| **E4** | Crea una playlist vacía y añádele una canción desde la hoja | Primero degradado con iniciales; al añadir, aparece la portada sin reiniciar |
| **E5** | Mueve o quita canciones de las cuatro primeras y vuelve a la lista | El mosaico cambia sin reiniciar |
| **E6** | Renombra una playlist con mosaico | La portada se conserva |
| **E7** | Mira Liked Songs y un mix | Iguales que antes |
| **E8** | (Opcional) Con «reducir movimiento» del sistema activado | Las portadas aparecen sin fundido |
| **E9** | (Opcional) Con lector de pantalla (Narrador/TalkBack) | El nombre de la playlist se anuncia una vez, no varias |

## Qué necesito de ti

- Para E1–E9: **bien**, o qué viste (pantalla y plataforma).
- Si todo va bien, tu **APROBADO** de M28.
