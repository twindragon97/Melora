# Proyecto Melora exportado de Claude Design

**Carpeta de destino de la exportación.** El owner deja aquí lo que exporte de su proyecto **Melora** en
claude.ai/design (2026-12-01, M30).

## Por qué existe esta carpeta

Dos motivos, y el segundo tiene fecha:

1. **Derivar el tema claro de su diseño y no inventarlo.** La primera paleta clara que propuse se rechazó
   (`07c88982`), y la decisión **D-408.3** dice que la paleta sale de su sistema y la aprueba él. Desde una captura
   los colores sólo se aproximan; desde los ficheros son exactos.
2. **Claude Design en solitario cierra el 14 de diciembre de 2026.** Lo que no esté en el repositorio antes de esa
   fecha hay que darlo por perdido.

**Por qué no se trajo con la herramienta:** `DesignSync` **sí** quedó autorizado, pero sólo ve proyectos del tipo
*design system*, y el único que lista (`Design System`, `019e0994-…`) está **vacío**. El proyecto Melora es de otro
tipo y no es alcanzable por ahí.

## Qué conviene que contenga

Por orden de utilidad, sin que haga falta todo:

1. **CSS o tokens de color** — es lo único que da los valores exactos.
2. **HTML de las pantallas**, si la exportación lo incluye. Encaja con `Melora UI-UX Design/*.dc.html`, que ya es la
   fuente visual de verdad según `CLAUDE.md`.
3. **Capturas** de Home, inicio de sesión y Ajustes **en tema claro**, que son las tres pantallas en las que se vieron
   los fallos.

## Los tres fallos que esto tiene que resolver

Medidos sobre el emulador el 2026-12-01 y rechazados por el owner:

1. **El recuadro del campo de contraseña no se ve**: se funde con el fondo.
2. **La barra inferior conserva su degradado negro superior**, que en oscuro funde el contenido con el fondo y en
   claro sólo ensucia. No es un tono mal elegido: es un elemento que sobra en claro.
3. **No existe un color para «texto sobre imagen o acento».** En oscuro era blanco por casualidad —porque el texto
   normal ya era blanco—, así que al invertir la paleta los títulos de los mixes quedaron ilegibles sobre carátulas
   oscuras y el texto de «Sign in» salió negro sobre el degradado.
