# M27 · Auditoría de F9 (montaje escribible de carátulas)

`git show a38c545d`, 2026-10-26. Auditoría de sólo lectura, transcrita por el orquestador.

**Veredicto: PASS.** No hay vulnerabilidades confirmadas.

## Comprobado

**La api no puede escribir fuera de `artwork`.** `media:/data/media:ro` sigue puesto, y el segundo montaje
sólo expone `artwork`.
- Un enlace simbólico que cree la api se resuelve en su propio espacio de montaje. Escribir a través de él
  da EROFS, y renombrar o enlazar entre montajes da EXDEV.
- Hoy ni el worker ni ningún backup recorren `artwork`.

**`media-init` no recibe nada que no necesite:**
- no lleva variables de entorno, ni llavero, ni `instance`;
- se ejecuta como `melora`, con `restart: "no"` y argumentos fijos sin shell;
- tiene el mismo endurecimiento que la api.

**No hay conflictos** con healthchecks, sistema de ficheros de la raíz ni `tmpfs`.

## Bajas, anotadas en `improvements.md` §30

- **H1:** quien pueda escribir en la raíz del volumen (el worker o el anfitrión) podría sustituir `artwork`
  por un enlace a `audio`. Remedio: `media-init` falla si `artwork` es un enlace.
- **H2:** `volume.subpath` exige Docker 26 o superior. Si una herramienta ignorara la clave, el montaje sería
  `media` entero en lectura y escritura. Remedio: declarar la versión mínima y comprobar al arrancar.
- **H3:** endurecimiento gratuito de `media-init`: `network_mode: none`, `read_only`, `cap_drop: [ALL]` y
  `no-new-privileges`. Los dos últimos convienen también a la api.
- **R1:** la prueba de arquitectura comprueba que `read_only` no aparezca en todo el bloque de la api. Se
  pondría en rojo si se endureciera la api. Remedio: limitar la comprobación a la entrada de `artwork`.
