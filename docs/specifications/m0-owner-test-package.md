# M0 — OWNER TEST PACKAGE

Fecha: 2026-09-22 · **`M0.status` = `ACCEPTED` · `UI_GATE` = `PASSED`
(aprobado por el owner el 2026-09-23)**

El guion se conserva como referencia: sirve para volver a validar M0 cuando el
cliente cambie, y las secciones E–H son el punto de partida de las pruebas de
escritorio de fases posteriores.

Guion de pruebas para aceptar (o rechazar) M0. Está pensado para recorrerse de
arriba abajo: **A–D en Android** y **E–H en Windows**, aunque las secciones
comunes se pueden repetir en las dos plataformas si quieres.

Cada paso tiene **qué hacer** y **qué debe pasar**. Si algo no coincide, anótalo
con la letra y el número del paso (por ejemplo `C-4`) y sigue adelante; no hace
falta que pares.

---

## 0. Qué es M0 y qué NO es

M0 es la app completa con **datos simulados**. No hay servidor, no hay red y no
hay audio.

No son fallos, son el alcance acordado:

- **No suena nada.** La reproducción es un cronómetro: la barra avanza, la
  canción termina y pasa a la siguiente, pero no hay sonido.
- **No hay imágenes de portada.** El prototipo tampoco las tiene: todas las
  carátulas son degradados con dos iniciales.
- **Nada se guarda al cerrar.** Cada arranque vuelve al mismo estado inicial.
- **El servidor no existe.** Cualquier dirección que escribas en el onboarding
  es aceptada por el mock; las direcciones de demostración están en `B`.
- **La fecha está congelada** en el 2026-09-16 a las 09:41, para que "hace 3
  días" signifique siempre lo mismo.

Las desviaciones deliberadas respecto al prototipo están listadas en
`docs/specifications/m0-visual-rework.md` §6, y las decisiones de producto
(`D-NN`) en `docs/discovery/open-questions.md`. Si un paso de este guion cita
una `D-NN`, ahí está el porqué.

---

## A. Arranque

**Android** (teléfono o emulador conectado por USB/adb):

```bash
cd C:\Users\Joel\Documents\Melora\MeloraClient && flutter run -d android
```

**Windows**:

```bash
cd C:\Users\Joel\Documents\Melora\MeloraClient && flutter run -d windows
```

Credenciales del mock: usuario **`joel`**, contraseña **`melora`**.

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| A-1 | Abrir la app | Splash con el logotipo y el degradado de marca, y de ahí a la pantalla de conexión al servidor. En Windows todo el onboarding va centrado en una tarjeta, no a pantalla completa |
| A-2 | Mirar el shell | Android: barra inferior de 5 pestañas. Windows: barra de título propia con buscador centrado y barra lateral izquierda |
| A-3 | Cerrar y volver a abrir | Vuelve al principio: M0 no persiste nada |

---

## B. Onboarding: servidor y sesión

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| B-1 | Escribir `http://melora.example.com` y continuar | Se rechaza: HTTP solo se admite en direcciones privadas o locales (`D-48`) |
| B-2 | Escribir `https://melora.example.com` | Se acepta y pide iniciar sesión |
| B-3 | Escribir `https://unreachable.melora.io` | Error de servidor inalcanzable, con opción de reintentar |
| B-4 | Escribir `https://old.melora.io` | Servidor incompatible: pide un cliente más nuevo |
| B-5 | Escribir `http://192.168.1.50:8080` | Se acepta: es una dirección privada |
| B-5b | Escribir `http://10.0.0.1.example.com` | Se rechaza: parece una IP privada, pero es un dominio público cualquiera |
| B-5c | Escribir `melora.example.com`, sin `https://` | Se acepta y se completa como `https://`, nunca como HTTP |
| B-6 | Volver a `https://melora.example.com`, usuario `joel`, contraseña incorrecta | Error de credenciales, sin decir cuál de los dos campos falla |
| B-7 | Entrar con `joel` / `melora` | Entra a Home. La versión del servidor solo se ve ya dentro (`D-23`) |
| B-8 | Marcar "recordar dispositivo" antes de entrar | Se acepta; no cambia nada visible hasta Ajustes → Cuenta, donde aparece la sesión |

---

## C. Navegación (Android)

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| C-1 | Tocar las 5 pestañas: Home, Search, Library, Downloads, Profile | Cada icono se rellena con el degradado azul→morado al estar activo, y el resto quedan en contorno |
| C-2 | Entrar en un álbum desde Home, cambiar a Search y volver a Home | Home sigue dentro del álbum: cada pestaña mantiene su propia pila |
| C-3 | Volver a tocar la pestaña que ya está activa | Regresa a la raíz de esa pestaña |
| C-4 | Con algo sonando, tocar el mini-reproductor | Abre el reproductor grande por encima de la barra de pestañas |
| C-5 | Mantener pulsada una canción de una lista | Abre la hoja de acciones desde abajo, **por encima** de la barra de pestañas, no tapada por ella (`D-11`) |
| C-6 | Cerrar esa hoja deslizando hacia abajo o tocando fuera | Se cierra y deja la pantalla intacta |
| C-7 | Ir a Downloads con descargas activas | La pestaña muestra la insignia con el número de descargas vivas |

---

## D. Reproducción simulada (Android)

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| D-1 | Reproducir una canción desde un álbum | Aparece el mini-reproductor flotante, con la barra de progreso al pie ocupando todo el ancho de la tarjeta y avanzando desde la izquierda |
| D-2 | Mirar la lista mientras suena | La canción en curso muestra el ecualizador animado en lugar de su número |
| D-3 | Pausar | El ecualizador **se detiene**; al volver a dar a play, vuelve a animarse |
| D-4 | Abrir el reproductor grande | Carátula grande centrada, controles y, debajo, los dos botones al pie sin un hueco vacío entre medias |
| D-5 | Girar el teléfono o probar en una pantalla pequeña | Nada se desborda ni queda cortado |
| D-6 | Abrir la cola | La canción en curso va en una tarjeta destacada arriba, y debajo lo que viene después |
| D-7 | Dejar que termine una canción | Pasa sola a la siguiente de la cola |
| D-8 | Tocar el corazón en el mini-reproductor | Se marca como favorita y aparece en Library → Liked |

---

## E. Escritorio: shell y densidades (Windows)

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| E-1 | Maximizar la ventana (≥1280 px de ancho) | Barra lateral completa con etiquetas, lista de playlists debajo, y panel derecho de "en reproducción" fijo |
| E-2 | Estrechar la ventana a ~1200 px | La barra lateral sigue completa, pero el panel derecho pasa a superponerse en vez de ocupar sitio |
| E-3 | Estrechar por debajo de 1100 px | La barra lateral se reduce a iconos |
| E-4 | Volver a maximizar | Recupera el layout completo sin recargar ni perder la pantalla en la que estabas |
| E-5 | Buscar desde el campo de la barra de título | Lleva a Search y escribe ahí mismo, sin perder lo tecleado |
| E-6 | Usar las flechas atrás/adelante de la barra de título | Recorren el historial de navegación |
| E-7 | Clic **derecho** sobre una fila de canción | Menú contextual junto al cursor (`D-11`: en escritorio es clic derecho, no pulsación larga) |
| E-8 | Tocar el avatar arriba a la derecha | Lleva a **Ajustes**: en escritorio no hay pantalla de Perfil (`D-20`) |
| E-9 | Estrechar la ventana hasta ~1000 px estando en un álbum | La columna "Álbum" de la tabla de canciones desaparece en vez de desbordarse |
| E-10 | Intentar encoger la ventana todo lo posible | Se planta en 1000×760, y a ese tamaño la conexión y el acceso se ven enteros |

---

## F. Biblioteca, descargas y privacidad

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| F-1 | Abrir Library | Pestañas de Playlists, Álbumes, Artistas, Liked e Historial; los contadores son **tuyos**, no de la instancia (`D-03`) |
| F-2 | Crear una playlist nueva y añadirle canciones | Se abre el formulario (nombre y descripción), y al crearla se ve la playlist nueva; aparece en Library y en la barra lateral de escritorio |
| F-2b | Justo después de crearla, pulsar "atrás" | Vuelve al índice de playlists, no a Home |
| F-3 | Editar una playlist existente y reordenar/quitar canciones | Los cambios se ven al instante en la pantalla de la playlist |
| F-4 | Abrir Downloads | Aparecen tus peticiones, incluidas las que el catálogo ya te atribuía, con su estado |
| F-5 | Mirar una descarga en curso | Progreso que avanza y estado coherente; la calidad se muestra como Alta/Media/Baja, nunca en porcentaje (`D-33`) |
| F-6 | Abrir una descarga marcada como "necesita tu elección" | Pantalla de candidatos para elegir cuál es la buena |
| F-7 | Mirar una descarga fallida | Sale como fallida y con opción de reintentar; **no** se confunde con "necesita tu elección" (`D-82`) |
| F-8 | Usar "Descargar todo" en un álbum donde ya hay canciones descargadas | Solo encola lo que falta |
| F-9 | Mirar descargas pedidas por otras personas | Se ve que el servidor las está trayendo, pero **no quién** las pidió (`D-83`) |
| F-10 | Recorrer la app buscando cualquier cosa "social" | No debe haber seguidores, comentarios, compartir ni actividad de otros (`D-46`) |

---

## G. Integraciones simuladas

**Last.fm** (Ajustes → Cuentas vinculadas → Last.fm):

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| G-1 | Sin vincular, mirar Home | No hay mixes ni recomendaciones, y se explica que hace falta Last.fm (`D-14`). No aparece ningún hueco de relleno inventado (`D-49`) |
| G-2 | Vincular Last.fm | Pasa por "vinculando" y queda vinculada, con aviso de que se está calentando |
| G-3 | Con la cuenta en "calentando" | Se dice que aún no hay datos suficientes, sin inventar recomendaciones |
| G-4 | Con la cuenta lista (Ajustes → Estados de demostración → Last.fm → Linked) | Home muestra mixes y recomendaciones, con la atribución a Last.fm donde corresponde (`D-50`) |
| G-5 | Desvincular | Pide confirmación y, al aceptar, Home vuelve a G-1 |

**Importación de Spotify** (Search → pegar un enlace, o Ajustes → Importar):

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| G-6 | Pegar `https://open.spotify.com/playlist/37i9dQZF1DX82Gpe9CVsdC` en el buscador | Ofrece importar la playlist en vez de buscarla como texto |
| G-6b | En Android, entrar a importar desde Library → Playlists y volver atrás | Vuelve a Playlists, sin saltar a la pestaña de Search |
| G-7 | Continuar con la importación | Vista previa con nombre, autor y número de canciones antes de confirmar nada |
| G-8 | Confirmar la importación | Progreso canción a canción y, al final, un resumen con encontradas, ya presentes, pendientes, necesitan elección y fallidas |
| G-9 | Importar con "descargar lo que falte" desactivado | No encola descargas: solo crea la playlist con lo que ya hay |
| G-10 | Importar `https://open.spotify.com/playlist/PROVIDERDOWN000000000` | Estado de proveedor no disponible, explicado y con reintento (`D-40`) |
| G-11 | Pegar un enlace que no sea de Spotify | Se trata como búsqueda normal, sin ofrecer importar |
| G-12 | En la pantalla de importar, escribir cualquier cosa que no sea un enlace y pulsar "Look up playlist" | Avisa bajo el campo y no arranca nada |

---

## H. Ajustes, administración y estados de demostración

| # | Qué hacer | Qué debe pasar |
|---|---|---|
| H-1 | Recorrer Ajustes: Cuenta, Apariencia, Notificaciones, Privacidad, Ayuda | Todas abren y ninguna repite opciones de otra (el idioma vive solo en Apariencia) |
| H-2 | Ajustes → Cuenta → sesiones activas | Cada sesión dice plataforma y última actividad; **nunca** IP ni ciudad (`D-28`) |
| H-3 | Ajustes → Estados de demostración → Rol → `listener` | Desaparece la administración de la app |
| H-4 | Volver a rol `owner` o `admin` | Reaparecen las secciones de administración: Usuarios, Cola, Almacenamiento, Proveedores (`D-05`, `D-20`) |
| H-5 | Administración → Usuarios | Lista de usuarios e invitaciones; las invitaciones caducadas **no** cuentan como pendientes |
| H-6 | Administración → Almacenamiento | Barra de disco con leyenda y cifras de la instancia (solo visibles para administradores, `D-03`) |
| H-7 | Estados de demostración → poner Home, Search, Library y Downloads en `loading`, `empty` y `error` | Cada pantalla muestra su versión correspondiente, sin pantallas en blanco ni textos de relleno |
| H-8 | Estados de demostración → Conexión → recorrer las fases | La app refleja cada fase de conexión |
| H-9 | Estados de demostración → "Restablecer" | Todo vuelve al estado inicial de la demo |
| H-10 | Ajustes → Cerrar sesión | Vuelve al onboarding; al entrar otra vez, la app está como al principio |
| H-10b | Antes de cerrar sesión, marcar un favorito y poner algo a sonar; cerrar sesión y volver a entrar | No queda rastro de lo anterior: ni el favorito nuevo, ni lo que sonaba, ni la última búsqueda (`D-03`, `D-83`) |
| H-11 | Buscar texto en inglés a medio traducir o etiquetas sueltas | Todo el texto visible debe estar en `AppStrings`; anota cualquier cadena que se vea rara o cortada |

---

## Cómo devolver el resultado

Para cada fallo, basta con:

```
C-5 · Android · la hoja de acciones sigue tapada por la barra inferior
```

Y al final, una de estas tres:

- **APROBADO** — `UI_GATE` pasa a `PASSED` y se puede empezar M1.
- **APROBADO CON PEGAS** — se arreglan las pegas antes de abrir M1.
- **RECHAZADO** — se rehace lo señalado y se vuelve a pasar este guion.

Mientras no llegue un **APROBADO** explícito, M1 no empieza.

---

## Estado de la verificación automática

En el commit de entrega:

- `flutter analyze` — sin avisos.
- `flutter test` — 409 pruebas en verde, incluidas las de navegación que
  comprueban que **todas** las rutas de los dos shells abren su pantalla.
- Revisión de código y auditoría de seguridad de M0 — hallazgos y qué se hizo
  con cada uno en `m0-visual-rework.md` §7 y §8.

Ninguna de esas pruebas sustituye a este guion: cubren lógica y estructura, no
la sensación de usar la app.
