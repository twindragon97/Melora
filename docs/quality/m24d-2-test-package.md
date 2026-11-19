# M24d-2 · Paquete de prueba: fusionar artistas duplicados

Especificación `docs/specifications/m24d-merge.md` (D-327, D-374/375/376, D-377, D-378, D-379). Es la **última pieza
de M24**: M24a, M24b, M24c y M24d-1 (pistas) ya los aprobaste tú.

**Cambia el servidor y hay migración, y las dos cosas ya están hechas en tu máquina.** Reconstruí `api` y `worker`
y, con ello, tu base pasó de `0072` a `0074_catalog_merge_artists` — la migración la aplica el arranque de la API,
así que no hay ningún paso manual que se pueda olvidar. Medido antes y después.

## Antes de empezar

En el móvil hace falta la app nueva. Desde `MeloraClient`:

```powershell
flutter run
```

Y para el escritorio, cerrando antes el que tengas abierto:

```powershell
$env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

## Qué cambia para ti

Todo vive en **Perfil → Duplicates**, que antes sólo sabía de pistas.

- **La pantalla tiene ahora dos pestañas, Tracks y Artists** (D-377). La de artistas se pide sólo al abrirla.
- **La fila de Perfil suma los dos tipos:** con 2 pares de pistas y 2 de artistas dice «4 possible duplicates».
- **Comparar dos artistas** enseña de cada uno su enlace de YouTube Music, su MusicBrainz, **cuántas pistas y
  álbumes tiene** y cuándo entró. El recuento de pistas es nuevo en el servidor (D-378) y sirve para elegir cuál
  conservar sin salir de la pantalla.
- **Fusionar** mueve las pistas y los datos de los oyentes al que se queda, y deja aviso con **Undo**.
- **Deshacer** funciona desde el aviso y desde **Merge history**, que también tiene las dos pestañas y **abre en la
  que venías**. Al deshacer, el par vuelve a la lista.
- **«Not a duplicate»** saca el par de la lista, con aviso y cuenta atrás para deshacerlo.
- **Si no queda ninguno:** «No possible duplicates», con el texto propio de artistas.

En tu catálogo hay **dos pares reales**: Guns N' Roses y Wind Rose, cada uno con un artista de 1 pista y otro de 3.

## Medido por mí

- **Servidor:** batería de integración completa, **3134 pasadas y 1 saltada**, sin ninguna roja (2 h 16 min).
- **App:** **5129 pruebas, todas verdes**, y `flutter analyze` sin un solo aviso.
- **Las seis puertas pasadas** —revisión, auditoría y dos re-revisiones— **sobre el árbol que te entrego**: desde el
  commit revisado no ha cambiado ni una línea de `lib` ni de `src`.
- **Las dos funciones de base de datos que corren en tu servidor coinciden byte a byte con el fichero** del
  repositorio (comparación de solo lectura, md5 y longitud).
- **Recorrí yo el emulador contra tu servidor real**: diez escenarios de artistas, cada uno visto en pantalla **y**
  medido en la base. Está en `docs/specifications/m24d-merge.md` §5.1.21 con la tabla.
- **Tu base quedó como la encontré:** 120 artistas y 622 pistas, ninguno fusionado, ningún descarte. Lo único que
  dejé son **cuatro entradas en «Merge history», todas marcadas «Undone today»**, y 16 eventos de auditoría
  simétricos (4 fusiones, 4 deshechas, 4 descartes, 4 restaurados).

## Lo que NO vi en pantalla, y lo digo

Los cuatro tienen prueba automática; ninguno está visto por mí:

1. **La shell de escritorio.** No puedo capturar tu pantalla, y no lo he rodeado. Las pantallas de escritorio
   —la tabla de artistas con sus recuentos, comparar y el historial— están cubiertas por pruebas de widget. **Es lo
   primero que te pediría mirar.**
2. **El `403`** de la pestaña de artistas (hace falta una cuenta de administrador que no sea Owner).
3. **El caso bloqueado**, cuando los dos artistas tienen **MBID distintos**: no se puede fusionar y la pantalla lo
   explica. En tu catálogo no hay ningún par así, porque en los dos sólo un lado tiene MBID.
4. **La redirección** al abrir un artista ya fusionado. No se puede ver con tus dos pares por un motivo ajeno al
   merge: un artista sin ninguna pista descargada no tiene ficha, y ésos tienen 3 pistas y 0 descargadas. Está
   anotado en `improvements.md` §64.2, con la comprobación de que **no deja enlace roto**: la búsqueda no ofrece
   ese artista entre lo que hay en tu servidor.

## Abierto y anotado, no arreglado

- **`improvements.md` §64.1** — la fila «Duplicates» de Perfil no se rehace al volver a esa pantalla: sólo cuando
  haces algo desde la app. Si cambias algo desde otro sitio, el número queda viejo hasta reiniciar.
- **§64.2** — lo del artista sin pistas descargadas, de arriba. Es de M9, no de esta pieza.
- **§63** — los restos de las revisiones, con su receta cada uno. No se tocaron porque cada línea nueva obliga a
  otra ronda completa de revisión y auditoría.

## Qué necesito de ti

Que lo uses, sobre todo **en escritorio**, y me digas lo que encuentres. **El APROBADO es tuyo**, y con él M24
queda cerrado entero.
