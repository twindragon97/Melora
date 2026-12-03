# M30 · Paquete de prueba: español

Segunda mitad de M30. El tema claro tiene su propio paquete (`m30-test-package.md`) y ya lo diste por bueno; éste es
**sólo el idioma**. De `422f8d6f` a `a5004731`: **99 ficheros de cliente, 8894 añadidas, 2600 borradas**, en **43
commits**. Para ver el aviso nuevo del selector (D-419) necesitas un cliente compilado desde ese commit o posterior.
**El servidor no cambia**, así que no hace falta reconstruir la imagen ni migrar nada.

## Tu parte

1. **Ajustes → Apariencia → Idioma → Español.** El cambio es inmediato: no hace falta reiniciar.
2. **Recorre tus pantallas de siempre en español**, y en el móvil **también la administración**. Lo que busco que
   encuentres, porque las pruebas no lo ven:
   - **Una palabra que no dirías así.** La voz la fijan tus dos diseños; lo que no venía en ellos lo escribí yo y
     está marcado como mío en el catálogo. Las palabras de los agentes ya las aprobaste (D-418).
   - **Un texto cortado o que se salga.** Ver lo medido abajo: en el móvil no encontré ninguno nuevo.
   - **Algo que siga en inglés** y no sea un nombre propio. Se quedan en inglés **a propósito**: los títulos de los
     mixes («Daily Mix 1», D-416), la casilla «Classics» de Explorar (D-420), «Last.fm», «Spotify» y el nombre del
     idioma «English».
3. **Abre el escritorio en español.** **Esto no lo ha visto nadie** (ver abajo).
4. **Vuelve a English** y comprueba que todo sigue como lo conocías.

## Lo que cambia para ti

- **La app está en español** salvo tres cosas (`improvements.md` §118 F):
  - lo que viene del **servidor**: sus mensajes de error y los códigos crudos de algunos eventos del registro de
    auditoría;
  - los nombres propios;
  - «Classics».

  Por eso, decisión tuya de hoy (D-419), el selector de idioma **ya no dice** «la traducción está en curso». **Una
  corrección:** al preguntarte eso te dije que sólo quedaba lo del servidor. Después encontré «Classics» mirando la
  pantalla, y un barrido de literales sueltos no encontró más (D-420).
- **Números a la española:** «12.480» con punto desde 5 cifras, «1234» sin separador (D-417), y decimales con coma
  («44,1 kHz», «1,1 TB»). En inglés sale exactamente lo de antes.
- **Fechas a la española:** «4 nov, 18:12», «mié, 2 dic».
- **Singulares y género concuerdan:** «1 no está en tu servidor», «Sesión privada activada».
- **Un arreglo de seguridad que no era del idioma y apareció por el camino:** en el registro de auditoría, un nombre
  visible escrito como `{target}` podía hacerse pasar por otra cuenta en la frase. Pasaba **en los dos idiomas**.
  Ahora las frases se rellenan de una sola pasada, y una prueba de arquitectura impide volver a encadenarlas
  (ADR-0045, última adenda).

## Medido por mí, sobre este árbol exacto

- `flutter analyze`: **sin avisos**.
- Batería: **`+5583: All tests passed!`**, con la línea de resumen leída y sin interrupciones.
- **Prueba de claves:** toda cadena de la app tiene su entrada española; cada traducción conserva sus marcadores; el
  contexto de cada clave pertenece a una lista cerrada; una clave sin traducir **cae al inglés**, nunca a una
  traducción equivocada.
- **Las pruebas de humo y de rutas del móvil corren también en español.** La de humo usa la fuente de pruebas, que
  es el doble de ancha que la real, así que es **más estricta** que tu teléfono.

## El recorrido en el emulador, hecho por mí (2026-12-03)

En español: Inicio, un mix, el reproductor, la cola, Perfil, Apariencia, y en la administración Almacenamiento con
copias de seguridad, Proveedores, Ajustes del servidor, Registro de auditoría, Usuarios, la ficha de una cuenta,
Duplicados y Comparar. **Todo cabe.** Para ver el reproductor y la cola **reproduje una pista**, con tu permiso:
«Power Train», pausada en **1:27 de 4:04**, por debajo de la mitad. Por la regla de Last.fm (la mitad o 4 minutos)
**no debería haber scrobble**, pero no lo he comprobado en tu cuenta de Last.fm. En tu historial de Melora
**no aparece**: lo miré después en Biblioteca → Historial. Para comparar con el inglés cambié el idioma de tu cuenta a
English un momento, y está **devuelto a Español**: lo comprobé en pantalla.

Este recorrido se hizo con el cliente de **antes** de D-419, así que en el aparato vi el aviso viejo. El nuevo lo
cubren dos pruebas, una de ellas de widget sobre la pantalla de Apariencia, pero **no lo he visto en un aparato**.
Después también miré Buscar → Explorar, y de ahí salió D-420.

### Segundo recorrido: todas las pantallas del móvil, con el cliente de `93124b3f` (2026-12-03)

Me pediste recorrer todas las pantallas antes de tu APROBADO. Unas cincuenta capturas, **todas en español**:

- **Inicio**, un álbum y su menú, el menú de una pista y «Añadir a playlist».
- **Buscar**: resultados, un álbum y un artista de fuera del servidor con su menú, el filtro de artistas y la página
  del género Rock.
- **Biblioteca**: Favoritos con su orden, Historial, Playlists, Álbumes, Artistas, un artista, una playlist con su
  orden y su editor, Crear playlist e Importar de Spotify.
- **Descargas** y el selector de versiones.
- **Perfil**: Editar perfil, Tu cuenta, Apariencia, Notificaciones, Privacidad, Last.fm, Ajustes, Servidor, Ayuda y
  Licencias.
- **Administración**: Usuarios y accesos, la cola de descargas del servidor y el registro de auditoría.

**En Apariencia ya se ve el aviso corto en el aparato:** «Auto sigue el idioma de tu dispositivo.»

Para no reproducir nada en tu cuenta, las filas de pista **sólo las mantuve pulsadas**, nunca las toqué. Tampoco
pulsé nada que borre, guarde, descargue o elija.

Lo que sigue en inglés, y por qué:

| texto | dónde | por qué se queda |
|---|---|---|
| biografías de artista | artista de fuera | vienen de Last.fm |
| «431K», «184K» | artista de fuera | texto del servidor, pintado tal cual |
| «Classics», títulos de mixes | Explorar, Inicio | D-420, D-416 |
| `catalog.album_import.refreshed`, «objetivo track» | auditoría | códigos crudos del servidor (§118 F) |
| «Recomendaciones en Home» | Last.fm | es **tu** traducción del diseño |
| «ADMIN» | administración | también tuya |
| «Powered by Flutter» | Licencias | literal fijo del propio Flutter |
| **«Android device», «Windows PC»** | Tu cuenta → Sesiones activas | **no se queda: D-421** |

**Lo que encontré y no estaba aceptado: el nombre de dispositivo.** Lo pone el propio cliente al iniciar sesión,
no el servidor. Decidiste traducirlo (D-421). Las sesiones que ya existen **seguirán en inglés hasta que vuelvas a
entrar** en ese dispositivo.

**Lo único que encontré cortado, y no es del idioma:** en las filas de un mix con botón de descarga, el estado sale
«No está en tu …». **Lo medí también en inglés** y sale «Not on your s…»: es el diseño de la fila, que ya lo cortaba
antes. Está en `improvements.md` §118 E con tres remedios, como decisión tuya.

## Revisión y auditoría

| vuelta | alcance | revisión | auditoría |
|---|---|---|---|
| Mecanismo | `422f8d6f..f09c727a` | **BLOCK** (barra lateral de escritorio congelada) → arreglado | una sola auditoría de todo el tramo: PASS, con un hallazgo arreglado, el de la suplantación |
| Tramos 1-11 | (mismo tramo) | PASS | (la misma) |
| Tramos 12-21 | (mismo tramo) | PASS | (la misma) |
| Re-cierre 1 | `f09c727a..350f8737` | PASS | PASS |
| Re-cierre 2 | `350f8737..506ef5c1` | PASS | PASS |
| Re-cierre 3 | el aviso del idioma (D-419) | PASS | PASS |
| Re-cierre 4 | `93124b3f..0e3c7497`, nombre de dispositivo (D-421) | PASS, dos menores anotados | PASS |

Los dos menores del re-cierre 4, que no se arreglan:
- La prueba nueva lee la plataforma del ordenador donde corre. En Windows, que es donde se ejecuta, la vi en rojo;
  en un Mac no detectaría nada, porque allí el nombre es «Mac» en los dos idiomas.
- Los cinco textos nuevos quedaron en medio de otro grupo del catálogo. Es sólo orden.

Con D-421 la batería da **`+5585: All tests passed!`** y `flutter analyze` sale **sin avisos**. **No lo he visto en
el aparato:** verlo exige cerrar sesión y volver a entrar, y no quise tocar tu sesión. Lo verás la próxima vez que
entres en un dispositivo con la app en español.

En el re-cierre 3, la primera batería dio **una roja**: una prueba que seguía buscando el aviso viejo. Mi encargo
afirmaba que ninguna prueba lo usaba, y era falso porque mi búsqueda miró otros fragmentos de la frase. Está
arreglada, y el mismo barrido encontró un comentario que seguía diciendo que la traducción iba a medias.

**Dos cosas que dije mal y corregí antes de que decidieras:** atribuí el punto de miles a la RAE, y no es así —la RAE
recomienda un espacio fino— (D-417). Y di por hecho que un barrido de listas congeladas estaba completo cuando un
`grep` de una línea se había dejado una; lo encontró la revisión.

## Lo que queda abierto, y de quién es

- **El escritorio en español no lo ha visto nadie.** La shell de escritorio pasa por el mismo catálogo y tiene
  pruebas propias (la barra lateral cambia de idioma sin reiniciar), pero **verlo** es mirar tu pantalla. Lo más
  probable, si algo chirría, es un texto largo en una columna estrecha.
- **El estado cortado en las filas de mix** (§118 E): decisión de producto tuya.
- **Defectos del inglés que la traducción destapó** (§118 A-D): «1 songs», «kept 1 days». No se tocan en M30.
- **Lo que deja abierto la revisión del mecanismo** (§119): unos 55 textos que ya nadie usa, texto ya guardado que
  conserva el idioma anterior hasta que se regenera, y bajos de seguridad anteriores a M30.
