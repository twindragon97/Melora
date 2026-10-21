# M19 · Paquete de prueba del owner

**Árbol entregado:** `main` hasta `ceaddaa` (revisión y auditoría sobre ese mismo árbol: R1–R20 de
`m19-review.md`). **Servidor:** imagen de `api` y `worker` reconstruida el 2026-10-21, base de
desarrollo migrada a `0034`. **Cliente Windows:** Release compilado el 2026-10-21.

Medido por el orquestador antes de entregar: cliente 2275 pruebas en verde y `analyze` limpio;
servidor 2830 unitarias en verde; integración 1175 en verde antes de S9d/S9e y las piezas de
integración posteriores (S9-IT, S9e, S10-IT) en verde. **Lo que aquí se pide es lo que las pruebas
no ven:** el comportamiento contra el servidor real y la sensación en pantalla.

## Cómo arrancar

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

Para el móvil (E6), el emulador o el teléfono con `flutter run` como siempre.

Pistas reales para probar: buscar **AC/DC**, **Avantasia** o **Led Zeppelin**. *The Scarecrow*
(Avantasia, 11 min) es la descarga larga; *Thunderstruck* abre siempre «Needs your pick». Para
el álbum de YouTube Music de E2, cualquier álbum que aparezca en «Not on your server yet».

## Escenarios

Los dos primeros son los **criterios heredados de M14**; sin ellos M19 no se aprueba.

| # | qué hacer | qué tiene que pasar |
|---|---|---|
| **E1** | «Download all» de un álbum de 3+ pistas (incluye *The Scarecrow* u otra de varios minutos: una corta puede acabar con sólo dos saltos de progreso); mirar Downloads | cada fila en descarga muestra la barra **avanzando** (al menos tres porcentajes distintos) antes de terminar; si la fuente no da tamaño, barra indeterminada |
| **E2** | «Download all» de un álbum de YouTube Music → Downloads → Cancel download; luego mirar la búsqueda, la página del artista y la del álbum | **ninguna fila se queda en «Matching»** en ninguna de las cuatro pantallas |
| **E3** | Downloads → una fila en «Needs your pick» (*Thunderstruck*) → elegir versión | pasa a «Matching»/«Queued» y **no vuelve atrás** |
| **E4** | una fila `failed` → **Try again** (en Downloads, y también en una fila de la búsqueda o del álbum externo) | pasa a «Queued» y luego a descarga con progreso; si el servidor lo rechaza, sale un aviso (no se queda muda) |
| **E5** | con descargas en marcha, reiniciar el `api` (orden abajo) | al volver, las filas muestran el estado correcto sin tocar nada |
| **E6** | móvil: con descargas en marcha, mandar la app a segundo plano 1 min y volver | al volver, el estado está al día |

Orden para E5 (PowerShell):

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
```

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml restart api
```

### Nuevo desde la revisión, a mirar de paso

- **Try again en una pista externa fallida** (búsqueda o álbum de YouTube Music): antes mostraba
  un «Download» que no hacía nada, o ningún botón. Ahora tocar la fila abre «Try downloading
  again?» y la pista vuelve a la cola. **Los textos son propuesta mía, revisables.**
- **Pulsar Download sobre una pista que ya falló antes**: sale «… failed before. Use “Try again”
  to retry it.» y la fila pasa a mostrar Try again. Dos toques, sin bucle.
- **Pista cancelada que otro usuario descarga después**: tras la siguiente relectura, se ve
  disponible.
- **Downloads → «Live updates paused»**: sólo debería aparecer si el canal lleva más de 3 min
  caído (por ejemplo, con el `api` parado). Texto propio, revisable.

## Pendiente de M14, se prueba aquí

- «Needs your pick» desde Downloads (= E3).
- «Try again» (= E4).

## Limitaciones conocidas (decididas, no son fallos)

- Si una pista estaba en `failed` en la lista y su salida fue como «no disponible», se ve
  `failed` hasta la siguiente relectura (spec §3 regla f); las dos ofrecen botón.
- El Try again de una descarga suelta desde la búsqueda vuelve a consultar al proveedor y cuenta
  para el tope diario de 100 (ADR-0020 §6, enmienda del 2026-10-21).
- La píldora Try again de una fila externa no se pinta deshabilitada mientras el reintento está
  en marcha; un segundo toque no hace nada (R20-B1).

## Qué devolverme

Por cada escenario: **bien** o **qué viste** (pantalla, qué hiciste, qué salió). El APROBADO es
tuyo.
