# M11 — Owner Test Package: matching

Fecha: 2026-10-04
Estado: **APROBADO el 2026-10-06**

En las dos partes que pediste: los casos de infraestructura los ejecuto yo y los
reporto; tú juzgas solo lo que se ve usando la app.

---

## 0. Qué hace M11, y por qué casi no lo vas a ver

M11 enseña a Melora a **identificar** una canción. Le das una que ya conoce
—título, artistas, álbum, duración, venidos de una playlist de Spotify o de tus
*loved tracks*— y decide **cuál de las grabaciones de YouTube Music es ésa**, o
reconoce que duda.

No es la búsqueda que tú usarás: eso es M7. Aquí tú no escribes nada.

**Y no expone ninguna pantalla ni ninguna dirección de la API.** Está
comprobado: ni una ruta, ni un trabajo de fondo. Es maquinaria que M12 («Needs
your pick», donde eliges cuando Melora duda) y M13 (la descarga) van a usar. El
plan lo dice en §224: *M11 se prueba de forma operativa, y su resultado visible
se valida en pantalla en M12.*

Así que **tu parte son dos minutos**, y es corta de verdad, no por recortarla.

---

## 1. Tu parte

### M11-CLIENTE-1 · Que nada se haya roto

| Campo | Contenido |
|---|---|
| `Purpose` | M11 reconstruyó la imagen del servidor y añadió dos migraciones. Nada debería haber cambiado para ti, y eso es exactamente lo que hay que comprobar. |

1. Abre la app (móvil o escritorio).
2. Entra y navega por el catálogo.
3. Cierra la app y vuelve a abrirla.
4. **En móvil**, mira tus sesiones activas en *Ajustes → Cuenta*. En escritorio
   esa lista no existe todavía, así que no la busques ahí -- avisarlo es más
   honesto que dejar que la busques.

`Pass criteria`: todo funciona igual que ayer. Si algo va distinto, **eso** es el
hallazgo.

> No hay nada nuevo que mirar a propósito. Si esperabas ver el buscador, es M7;
> si esperabas elegir entre candidatos, es M12.

---

## 1.1 Lo que dijo

Probó el 2026-10-04 y confirmó que la app seguía igual. **APROBADO el
2026-10-06.**

Encontró además sesiones desconocidas en su lista y las cerró suponiendo que
eran mías. Lo eran -- `curl`, de la auditoría de M5b -- pero la suposición era
el fallo: ver **D-109** y §2.3 del registro de M11.

## 1.2 Qué te pedía

- Si la app sigue como estaba: **APROBADO**.
- Si algo va distinto, dime **qué** y **dónde**, aunque no estés seguro de que
  sea un fallo. Las últimas veces, lo que encontraste preguntando «no sé si esto
  debe ser así» eran fallos reales.

---

## 2. Mi parte: ejecutada el 2026-10-04

### 2.1 Lo que de verdad prueba M11: resolver canciones reales

Toda la batería corre **sin red** a propósito, para fijar las reglas. Eso no
demuestra que el conjunto funcione contra YouTube Music, así que lo ejercité
entero con canciones de verdad (`scripts/resolve_real_tracks.py`):

```
Bohemian Rhapsody — Queen              RESUELTA sola, puntuación 100 de 100
Don't Stop Me Now — Queen              RESUELTA sola, puntuación 100 de 100
Smells Like Teen Spirit — Nirvana      RESUELTA sola, puntuación 100 de 100
(una canción inventada)                RECHAZADA, no se inventa nada
Bohemian Rhapsody (Live Aid) — Queen   NO LA ENCUENTRA (ver 2.2)
```

Lo de «Don't Stop Me Now» tiene mérito: el apóstrofo tipográfico era uno de los
fallos conocidos del algoritmo de referencia, y ya no lo es.

Cada decisión viene con su desglose —título 30, artista 25, duración 25, álbum
10, versión 10, audio oficial 5— que es lo que M12 enseñará cuando haya que
elegir.

### 2.2 El directo no se encuentra, y lo dejé así

`Bohemian Rhapsody (Live Aid)` no encuentra nada. Podría arreglarlo, y sería un
error: el código ya sabe separar el título de la etiqueta «Live», así que
aceptaría `(Live at Live Aid)`… y también **`(Live at Wembley)`**, que es otro
concierto. Dos directos de la misma canción son dos grabaciones distintas, y
confundirlas ensucia la biblioteca de **todos** los usuarios del servidor.

Prefiere decir «no sé» antes que acertar a medias. Y lo que rechazó queda
guardado con el motivo, así que en M12 verás «encontré éstas, las descarté por
el título» y podrás elegir tú.

### 2.3 Los tres gates: los tres devolvieron BLOCK

| | Hallazgos | Estado |
|---|---|---|
| Auditoría de seguridad | 9 | Cerrados · `m11-matching.md` §9 |
| Revisión de código | 17 | Cerrados · §10 |
| Re-auditoría de seguridad | 5 | Cerrados · §12 |

Hubo una tercera porque la revisión me hizo cambiar algo estructural -- cómo se
buscan los candidatos -- y eso había que volver a mirarlo. Hizo bien en volver:
**dos de los cinco hallazgos los creé yo arreglando los otros.**

Los tres encontraron fallos reales míos. Los más serios:

- **Una canción sin el nombre del artista se daba por identificada con la máxima
  confianza, sin comprobar nada.** Medido: una grabación de un grupo de karaoke
  entraba sola en la biblioteca compartida.
- **Unas pocas búsquedas colgadas dejaban a cualquiera sin poder iniciar
  sesión**, porque compartían los hilos con la verificación de contraseñas.
- **Un comentario mío afirmaba una mejora del buscador que no existía.** El
  código hacía lo mismo que el original y faltaban dos de las cuatro búsquedas.
- **Al añadir esas dos búsquedas que faltaban, rompí las otras dos.** Una subida
  casera de YouTube se asociaba sola si YouTube Music la ponía arriba -- algo
  normal en cualquier canción con videoclip. Y peor: **las canciones fáciles
  dejaron de identificarse solas**. Lo cuento entero en 2.4, porque es lo único
  de este milestone que habría cambiado lo que tú ves.

### 2.4 Lo que rompí arreglando, y cómo lo vi

El fallo serio de verdad no lo encontró ninguna de las auditorías: lo encontré
**volviendo a resolver las mismas cinco canciones contra YouTube Music**, por
rutina, después de corregir lo demás.

```
Bohemian Rhapsody — Queen     antes: RESUELTA sola, 100 de 100
                              después: «no estoy seguro», 75
Don't Stop Me Now — Queen     igual
```

La causa: YouTube Music tiene varias listas de resultados, y la primera -- la del
«resultado destacado» -- devuelve **las mismas canciones pero sin la duración y
sin el álbum**. Melora se quedaba con esa versión incompleta, así que no podía
comprobar la duración y se volvía prudente. La búsqueda que añadí para encontrar
*más* estaba identificando *peor*.

Ahora junta las dos versiones de la misma canción y vuelve a comprobar los
filtros sobre la ficha completa. Las tres vuelven a resolver solas, y una mejoró:
`Smells Like Teen Spirit` antes elegía una mezcla alternativa y ahora elige la
del disco.

**Por qué lo cuento.** Las pruebas automáticas no podían verlo: el proveedor
falso que usan devuelve siempre fichas completas, más amables que las de verdad.
Es la segunda vez en M11 que ese falso esconde un problema. Por eso el script
que habla con YouTube Music de verdad existe, y por eso lo vuelvo a pasar
después de cada cambio.

### 2.5 Estado al cerrar

- `1186 passed, 3 skipped`.
- Migraciones `0011` y `0012` aplicadas a tu instancia.
- El servidor construye, arranca y responde.
- Cada corrección verificada **rompiendo a propósito** lo que dice proteger.

### 2.6 Lo que mi ejecución NO prueba

Corrió en **tu máquina de desarrollo**, contra el YouTube Music de hoy. YouTube
Music cambia su catálogo y su orden de relevancia sin avisar, así que los
resultados de §2.1 son una foto, no una garantía: por eso ese script vive en
`scripts/` y no entre las pruebas automáticas.

---

## 3. Lo que queda abierto, dicho para que no parezca olvido

- **Los umbrales son hipótesis**, no medidas. Se eligieron razonando sobre
  silencios al final de las canciones y sobre cuánto recorta una edición de
  radio. Calibrarlos necesita un corpus que decidiste aplazar (D-60), y por eso
  todos son ajustables sin tocar código.
- **El modo de comparación no apaga todo.** Revierte las decisiones (umbrales,
  bandas) pero no la normalización de texto, que está entretejida. Comparar con
  él mide una cosa útil, pero no «Melora contra el original».
- **Distinguir un directo de otro** necesita lugar y fecha, y eso hoy no se
  extrae. Apuntado para la calibración.
