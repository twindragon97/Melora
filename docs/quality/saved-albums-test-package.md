# Álbumes guardados y vista única de álbum · Paquete de prueba

Cubre la corrección de M10 (D-257..D-260: guardar un álbum lo copia a tu servidor) y la vista única de álbum que
pediste después (D-261..D-264).

## Antes de empezar: la app nueva

**Tu servidor ya está reconstruido, y la app que tienes instalada ya no abre ningún álbum** hasta que lances la
nueva: la página de álbum cambió de forma (no era un cambio aditivo). Lánzala desde `main`, en PowerShell, desde
`C:\Users\Joel\Documents\Melora\MeloraClient`:

```powershell
$env:VCToolsVersion = "14.44.35207"; flutter run -d windows
```

```powershell
flutter run
```

La primera es el escritorio de Windows; la segunda, el emulador o el teléfono, como siempre.

## Qué cambia para ti

- **Guardar un álbum de YouTube Music** lo copia a tu servidor: título, artista, carátula y lista de canciones,
  sin audio. Desde entonces se abre desde tu servidor, sin preguntar a YouTube Music, y se actualiza solo en
  segundo plano si tiene más de 30 días. Quitarlo de la biblioteca no borra la copia.
- **Tus 4 álbumes guardados ya se convirtieron**, con su fecha original: Moonglow, Ghostlights, Power Train y
  Angel Of Babylon.
- **Una sola página de álbum.** Da igual por dónde entres (Biblioteca, Home, Recently played, búsqueda, artista,
  «Ir al álbum», «Reproduciendo desde»): siempre la misma pantalla. El servidor decide de dónde la rellena: tu copia
  si la tienes, lo que hay en tu servidor si el álbum sólo existe ahí, o YouTube Music en vivo si no.
- **Canciones que desaparecen de YouTube Music:** salen en gris con «No longer available» y sin botón de
  descargar; lo que ya tengas descargado sigue sonando.
- **Tope:** como mucho 20 álbumes nuevos copiados al día por usuario. Guardar uno que ya está copiado no cuenta.

## Medido en tu servidor (tras reconstruir)

| Qué | Resultado |
|---|---|
| Tus 4 álbumes, abiertos por el id de tu servidor y por el de YouTube Music | La misma página, desde tu copia, guardados, «Descargar todo» activo |
| Back in Black y Highway to Hell (sólo en tu servidor) | Su página, como siempre |
| Un álbum de YouTube Music que no tienes | En vivo, sin escribir nada en tu servidor (siguen 4 copias) |
| Identificador mal formado / álbum que no existe | Aviso de no encontrado |
| Registros del servidor | Qué álbum de YouTube Music abres sale tapado |

**Medido por mí sobre el árbol entregado:** servidor, 3942 pruebas unitarias y de arquitectura y la batería de
integración completa (1532 en verde, 1 saltada); app, 2753 pruebas y análisis limpio.

**Revisión y auditoría:** la corrección y la vista única pasaron revisión y auditoría de seguridad, y todo lo
escrito después volvió a revisarse hasta quedar en PASS (`saved-album-import-review-audit.md`,
`unified-album-view-review-audit.md`). Lo menor queda en `improvements.md` §31 y §32.

## Escenarios (móvil y escritorio)

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Biblioteca → Moonglow (o cualquiera de los 4) | Se abre al momento, con sus canciones y su carátula, marcado como guardado |
| **E2** | Abre el mismo álbum desde Home, Recently played y desde la búsqueda → página del artista («Avantasia») → el álbum | Siempre la **misma** página |
| **E3** | En escritorio: búsqueda → artista → álbum guardado → **Atrás** → **Adelante** | Atrás vuelve al artista; Adelante, al álbum |
| **E4** | Busca un álbum de YouTube Music que no tengas y ábrelo | Se ve y suena lo que tenga audio. Pulsa **Guardar**: el corazón cambia al instante |
| **E5** | Vuelve a abrir ese álbum | Sigue guardado, y ahora aparece en tu Biblioteca |
| **E6** | En un álbum guardado, **Descargar** una canción y luego **Cancelar** | La fila cambia en cuanto contesta el servidor, en cada paso, sin volver atrás |
| **E7** | **Descargar todo** en un álbum guardado | Se pone en cola y el recuadro de estado y los contadores se van rellenando |
| **E8** | Abre Back in Black | Su página de siempre: reproducir, descargar, guardar |
| **E9** | Reproduce desde un álbum y pulsa «Reproduciendo desde» | Te lleva a esa misma página; en Recently played sale **una** tarjeta del álbum |
| **E10** | Quita un álbum guardado de la Biblioteca y vuelve a abrirlo | Sale como no guardado, y sus canciones siguen ahí |

## Qué necesito de ti

- Para E1–E10: **bien**, o qué viste (y en qué pantalla y plataforma).
- Si todo va bien, tu **APROBADO** de la corrección de álbumes guardados.
