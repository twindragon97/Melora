# M10 — Paquete de prueba del owner

> Preparado el 2026-10-17. El árbol que pruebas está revisado y auditado
> entero, incluidos todos los arreglos posteriores a la primera revisión
> (`docs/specifications/m10-saves.md` §4; restos en `docs/improvements.md` §25).

## 1. Lo que M10 añade, en una frase

**Tu biblioteca, de verdad.** El corazón guarda en tu servidor, puedes guardar
álbumes y seguir artistas, y Liked Songs, Albums y Artists de la biblioteca
dejan de ser atrezo.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| servidor (unitarias, arquitectura e integración, juntas) | 2876 verdes sobre el código final del servidor |
| cliente | 1633 verdes; `flutter analyze` limpio |
| revisión y auditoría | primera pasada del servidor: un hallazgo alto (volver a seguir a un artista oculto daba 404). Primera pasada de la app: un alto (tras Download la fila perdía el corazón), varios medios y la auditoría encontró que una respuesta tardía podía enseñar a B datos de A. Las re-revisiones encontraron además que, **al cerrar sesión, los controladores de biblioteca no se vaciaban** (una escritura de A en cola podía salir con la sesión de B), por cómo invalida Riverpod 3. Todo arreglado, cada ronda re-revisada y re-auditada: **PASS** en servidor y app |
| tu base | migraciones `0027` y `0028` aplicadas; tablas de likes, álbumes guardados y artistas seguidos creadas y **vacías** |
| api viva | con tu sesión: resumen `liked 0 · playlists 2 · álbumes 0 · artistas 0`; los tres listados 200; like, guardar o seguir algo inexistente 404; petición con cuerpo 413; las filas de tu historial traen su estado y la acción «like»; la página de un álbum ofrece «Save album» — **sin escribir nada** |
| builds | Windows abierta; APK instalado en el emulador, en Home con tu sesión |

No he dado ningún like ni guardado nada en tu base: **el primero lo haces tú
(prueba 1)**.

## 3. Lo que decidiste (resumen)

- **Corazón**, como el prototipo; «Add to playlist» sigue en el menú (D-185).
- Like también a canciones **sin audio** (D-186); **no** a resultados de
  YouTube Music: primero Download (D-188).
- Liked Songs: **lo último arriba**, vistas recordadas, Play y Shuffle; sin
  reordenar a mano (D-187).
- **Catalogue retirado** (D-189).
- Home de escritorio con Liked y tus álbumes; móvil sin cambios (D-190).
- «Recently added»: álbumes, artistas y playlists por fecha (D-191).
- En móvil, like desde el reproductor, el mini y el menú ⋯ (D-192).
- Se sigue a artistas del catálogo (D-193); guardar o seguir no hace nada más
  (D-194); todo se sincroniza **al abrir** (D-195).
- Liked Songs sale en **Recently played** (D-196); el perfil cuenta tus likes
  (D-197).

**Cómo llegar a un álbum real** ahora que no hay Catalogue: **buscando**
(«AC/DC», «Avantasia», «Led Zeppelin», «Queen»), desde **History** o desde «Go
to album» de una canción. Para las pruebas 3 y 4 usa una de esas **13 reales**
que aún muestre **Download**: las de ejemplo (Iron Larkspur, Nebula Choir…) no
existen en YouTube Music y su descarga acaba siempre en «couldn't find», que es
lo correcto. Ojo: algunas tarjetas de Home móvil siguen siendo de ejemplo.

## 4. Qué probar

En **Windows** y **Android**.

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Con una canción sonando, pulsa el **corazón** (reproductor, mini o barra de escritorio) | se rellena, sale «Added to your Liked Songs» y la canción está en **Liked Songs**; el contador de la biblioteca sube |
| 2 | Vuelve a pulsarlo | se vacía, sale de Liked Songs |
| 3 | En la página de un álbum (ver §3), dale like a una canción real **sin audio** desde el menú ⋯ de la fila | entra en Liked Songs con su estado; tocarla ofrece la descarga |
| 4 | En **Liked Songs**, pulsa **Download** en esa canción | la fila pasa a «en cola» y avanza sola hasta poder reproducirse, **sin perder el corazón** |
| 5 | En Liked Songs: **Play**, **Shuffle**, y cambia la vista (fecha, título, artista, álbum); cierra y abre la app | la cola dice «Playing from» **Liked Songs**; la vista elegida se recuerda |
| 6 | Escucha algo **desde Liked Songs** la mitad o 4 minutos | aparece la tarjeta **Liked Songs** en Recently played de Home y abre Liked Songs |
| 7 | En la página de un álbum, **Save album**; en la de un artista, **Follow** | pasan a «Saved» y «Following»; salen en **Albums** y **Artists** de la biblioteca (artista con «N albums») y en «Recently added» del hub móvil |
| 8 | Quita el guardado y el seguimiento | salen de Albums, Artists y «Recently added» |
| 9 | En Albums, cambia a «By artist»; cierra y abre la app | ordenado por artista y recordado |
| 10 | Haz un like o un guardado en **un** dispositivo y abre la misma pantalla en el **otro** | ya se ve (se relee al abrir) |
| 11 | En Search, un resultado de YouTube Music («Not on your server yet») | **no** ofrece like |
| 12 | Biblioteca | ya no está **Catalogue**; el hub muestra los contadores reales (un guion mientras cargan) |
| 13 | Home de **escritorio** | el acceso «Liked songs» con tu número y tus álbumes guardados; sin guardados, ninguna tarjeta de álbum |
| 14 | Perfil (móvil) y ajustes (escritorio) | la cifra es tu número de likes |
| 15 | Cierra sesión y entra con **otro usuario**, si lo tienes | no ve nada tuyo: ni likes, ni guardados, ni seguidos, ni tu orden de vistas |

## 5. Desviaciones que decides tú

1. **Play y Shuffle** en Liked Songs (el prototipo no los tiene).
2. Liked Songs con **lo último arriba** (el prototipo añade al final).
3. **Corazón** en vez del «+» de Spotify.
4. Un solo aviso de error: «Couldn't update your library. Try again.»
5. Textos «Save»/«Saved» y «Follow»/«Following».
6. «Recently added» con artistas y playlists, **4 tarjetas**.
7. Catalogue retirado **sin sustituto** hasta el Home de recomendaciones: un
   usuario nuevo explora buscando.
8. Una vez escuchaste desde Liked Songs, su tarjeta **se queda** en Recently
   played aunque luego quites todos tus likes.
9. El vacío de Liked Songs del móvil también en escritorio; en escritorio su
   botón «Discover music» lleva a Search (en móvil, a Home).
10. Volver a dar like a algo que ya estaba **no lo sube** en Liked Songs.
11. **Sin permiso** para gestionar la biblioteca, o con una canción externa, el
    corazón del reproductor **no se pinta** (en vez de verse desactivado).
12. Guardar un álbum o seguir un artista **no** muestra aviso de éxito: el botón
    cambia a «Saved»/«Following».
13. Mientras llega el resumen, los contadores muestran **un guion**, no un 0.
14. Las pantallas de **ejemplo** (álbumes y artistas de demostración) ya no
    ofrecen guardar ni seguir.

## 6. Límites conocidos, no los reportes

- **Tocar una fila** de Liked Songs suena esa canción en contexto Liked; Play y
  Shuffle reproducen la lista en el orden que ves.
- Liked Songs, Albums y Artists cargan **todas sus páginas** al abrirse.
- En History y Search una fila **no cambia sola** tras pulsar Download (casi
  nunca están sin audio; anotado).
- Si dejas de seguir en otro dispositivo, aquí lo verás al **volver a abrir** la
  pantalla, no al momento (tiempo real en M19).
- Sin carátulas todavía (iniciales y degradados).

## 7. Cómo lanzarlo

Ya tienes las dos abiertas. Si cierras Windows:

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

## 8. Lo que cierra M10

Que los quince puntos te salgan bien en las dos plataformas, tu decisión sobre
las desviaciones de §5 y tu **APROBADO**. Lo que arregle después de tu prueba
vuelve a revisión y auditoría antes del APROBADO.
