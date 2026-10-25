# M15 · Paquete de prueba 3 del owner: subir canciones en «Matching…»

Responde a tu segunda prueba (2026-10-25). Tocar una canción para subirla en la cola **no hacía nada**,
sobre todo en un álbum abierto desde la página de un artista.

**Causa:** esas canciones estaban en **«Matching…»**, es decir, el servidor todavía las estaba
identificando en YouTube Music. La regla anterior sólo dejaba subir las que ya estaban «Queued». Tú
elegiste la **opción C** dentro de M15 (**D-243**, propuesta en
`docs/discovery/batch-identify-first-proposal.md`):

- una canción en «Matching…» **también se puede subir**, y pasa a ser la siguiente en identificarse;
- el servidor se despierta en cuanto la subes y vuelve a mirar el orden después de cada canción;
- se quita la espera de 6 s cuando no hay ninguna consulta a YouTube;
- las descargas individuales no cambian.

**Lo que encontré yo probando en el emulador**, y ya está arreglado:

- **Un parpadeo.** Al identificarse cada canción, su fila mostraba durante 2–4 s «Not on your server»
  con un botón **Download**, antes de pasar a «Queued». Lo reproduje con dos álbumes. Ahora pasa
  directamente de «Matching…» a «Queued». Lo comprobé con un tercer álbum.
- **La cabecera del álbum** contaba las canciones en «Matching…» como «Not on your server». Ahora tienen
  su propio contador, **«N Matching…»**, y las cifras suman siempre el total.

**Árbol entregado:** `main` hasta `f1c821f`.

**Servidor:** imagen reconstruida el 2026-10-25, después de X13.

**Cliente Windows:** te lo dejo abierto (`flutter run -d windows`, depuración, árbol de arriba).

**Revisión y auditoría:**
- la revisión **bloqueó dos veces**:
  - por el número de puesto (`#n`) cuando hay dos lotes intercalados;
  - por contar dos veces las «Matching…» en un álbum del catálogo;
- las dos cosas se arreglaron, y después la revisión y la auditoría quedaron en verde sobre ese mismo
  árbol;
- las bajas que quedan están aceptadas en `improvements.md` §29.22 y §29.23.

**Medido por el orquestador antes de entregar:**
- servidor: 3114 pruebas unitarias en verde;
- servidor: la integración completa, **1334 en verde y 1 saltada**, sobre el árbol final;
- cliente: `analyze` limpio y las pruebas de cada arreglo en verde (el agente midió la batería
  completa: 2448).

## Cómo arrancar

Ya está abierto. Si lo cierras:

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraClient; $env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **G1** | Entra en un artista nuevo, abre uno de sus álbumes y pulsa **descargar todo** | Todas las filas pasan a «Matching…» y la cabecera dice **«N Matching…»**, no «Not on your server» |
| **G2** | En ese mismo álbum, toca una canción en «Matching…» de las de abajo | La fila **se resalta al instante** y sale **«Downloads next»**. Es la **siguiente en identificarse**: en Downloads aparece la primera de la cola |
| **G3** | Mira el álbum mientras se identifican las canciones | Cada fila pasa **directamente** de «Matching…» a «Queued», **sin** «Not on your server» ni botón Download entre medias |
| **G4** | Ve a **Downloads** y toca una fila en «Matching…» | Sube al frente de su lote **sin número**. Las filas en cola se renumeran desde #1 y **no saltan** cuando responde el servidor |
| **G5** | Con dos álbumes descargándose a la vez, toca una «Matching…» de uno de ellos en Downloads | Los `#n` de **los dos** álbumes quedan bien y no cambian al llegar la respuesta |
| **G6** | Repite G2 en el móvil (`flutter run`) | Igual que en escritorio. Yo lo probé en el emulador con «Legends» de Sabaton |
| **G7** | Lo del paquete 2 (F1–F7) | Sigue igual |

## Lo que sigue pendiente de ti (del paquete 2)

1. **Las esperas** («Waiting to start», etc.) son sólo texto, sin animación. ¿Lo dejas así o abro una
   pieza para darles movimiento a **todas**?
2. **Al subir una canción se anuncia «Downloads next»**, no el número de puesto. ¿Te vale, o prefieres
   que diga el número («#1 in queue»)?

## Qué necesito de ti

- Para G1–G7: **bien**, o qué viste.
- Tu respuesta a las dos preguntas.
- Si todo va bien, tu **APROBADO** de M15.
