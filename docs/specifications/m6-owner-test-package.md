# M6 — Owner Test Package: el catálogo

Fecha: 2026-09-28 · Estado: **PENDIENTE DE EJECUCIÓN**

Formato de `docs/implementation-plan.md` §9, igual que los de M0 a M5.

---

## 0. Qué cambia para ti en este milestone

**Por primera vez vas a ver datos que salen de tu servidor**, no del código de
la app. Artista, álbum y pista, con la lista de canciones de cada álbum.

Y por primera vez el camino de las pruebas **no es el que ya conocías**: entras
por Biblioteca → **Catálogo**. Esa entrada es temporal y está autorizada en el
plan (§8.3): la sustituye el buscador real en M7.

### 0.1 Lo que sigue siendo de ejemplo, a propósito

Todo lo demás. Inicio, Búsqueda, las playlists, Descargas y Administración
siguen con datos de demostración hasta su propio milestone (D-100).

Eso tiene una consecuencia que vas a notar y que conviene decir antes de que la
descubras probando: **la misma pantalla de álbum se comporta distinto según por
dónde entres**. Desde Catálogo trae datos del servidor; desde una tarjeta de
Inicio, datos de ejemplo. No es un fallo, es la decisión D-100 — cada mock se
retira en el milestone que le da un productor real. **Por eso cada caso de
prueba de abajo dice explícitamente por dónde entrar.** Si entras por otro
sitio, el resultado no cuenta.

### 0.2 Lo que todavía no se puede ver, y no es un fallo

- **Ninguna pista tiene audio.** Todo el catálogo sembrado está sin descargar,
  así que **todas** las canciones aparecen como no disponibles. No vas a poder
  comparar una disponible con otra que no lo esté: eso llega en M13.
- **Los botones de descarga están deshabilitados.** `Download` de una pista y
  `Download all` del álbum se ven, con el aspecto del diseño aprobado, y no
  hacen nada, porque la descarga no existe todavía (M13/M14). Es tu propia
  regla del 2026-09-16: visible pero deshabilitado, sin simular que funciona.
- **Follow artist y Save album también están deshabilitados** en las pantallas
  del catálogo real. Son datos privados tuyos y su milestone es M10. En las
  pantallas de ejemplo siguen funcionando como hasta ahora.
- **No hay carátulas.** Las portadas son el degradado con iniciales que ya
  conoces. Lo decidiste tú en D-98: las imágenes reales entran con la
  maquinaria de permisos de bytes que el audio necesita igual, y con su propia
  auditoría.
- **La página de artista no tiene "Similar artists" ni oyentes mensuales.**
  D-99 y D-32: no hay fuente real de ninguno de los dos, y no se inventan.

---

## 1. Preparación (la haces tú una vez)

### 1.1 Declarar el entorno — **imprescindible, y no es opcional**

M6 introduce una variable nueva. Tienes que añadir esta línea a tu `.env` del
servidor:

```
MELORA_ENVIRONMENT=development
```

**Por qué te lo pido a ti y no lo hago yo:** leer o escribir tu `.env` está
bloqueado en mi sesión por una regla de permisos, y no voy a dar la vuelta a
una regla de permisos. Así que esta línea la pones tú.

**Qué significa exactamente.** El comando que siembra el catálogo de
demostración **se niega a ejecutarse** si el entorno declarado no es
`development`. Y el valor por defecto —ausente, vacío, mal escrito, o
`Development` con mayúscula— es `production`, es decir, el que **no** siembra.
Está puesto así a propósito: un olvido de configuración no puede acabar metiendo
datos de mentira en una instancia real, porque eso no se arregla con una
disculpa. Tu instancia es donde quieres ver el catálogo de prueba, así que aquí
declararla `development` es lo correcto.

Cuando el catálogo venga de verdad de YouTube Music, esta línea se quita.

### 1.2 Reconstruir **los dos** servicios

Hay migración nueva (`0006`), así que vale la misma lección que te costó un
susto en M5: si reconstruyes solo `api`, el worker se queda con una imagen que
espera el esquema anterior y entra en bucle de reinicio — **haciendo lo
correcto**, que es negarse a arrancar contra un esquema que su código no
conoce.

```bash
docker compose up -d --build api worker
```

### 1.3 Sembrar el catálogo de demostración

```bash
docker compose exec api melora seed --demo-catalog
```

Debe imprimir un resumen con **4 artistas, 7 álbumes y 45 pistas**. Los datos
son fijos: el mismo comando produce siempre exactamente el mismo catálogo, y
ejecutarlo dos veces no duplica nada.

Si te dice que el entorno no es `development`, falta el paso 1.1.

Para dejarlo como estaba, en cualquier momento:

```bash
docker compose exec api melora seed --reset-demo-catalog
```

Ese comando borra **exactamente** lo que sembró y nada más, y sí funciona en
cualquier entorno: negarme a limpiar te dejaría con datos de ejemplo dentro y
sin forma soportada de quitarlos.

---

## 2. Casos de prueba

*(Se completan cuando la interfaz esté verificada; cada caso indica por dónde
entrar, los pasos y el resultado esperado de cada paso.)*
