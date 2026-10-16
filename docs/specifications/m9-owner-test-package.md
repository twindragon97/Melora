# M9 — Paquete de prueba del owner

> Preparado el 2026-10-17. El árbol que pruebas está revisado y auditado
> entero, incluidos todos los arreglos posteriores a la primera revisión
> (`docs/specifications/m9-playlists.md` §4; restos en
> `docs/improvements.md` §25).

## 1. Lo que M9 añade, en una frase

**Tus playlists, de verdad.** Las playlists de atrezo desaparecen: creas las
tuyas, les añades canciones (también las que aún no tienen audio), las
reordenas, las editas en un dispositivo y las ves en el otro.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| servidor (unitarias, arquitectura e integración, juntas) | 2643 verdes sobre el código final del servidor |
| cliente | 1385 verdes; `flutter analyze` limpio |
| revisión y auditoría | primera pasada: la revisión del cliente salió **FAIL** (dos cambios seguidos en una playlist daban un falso «changed somewhere else») y la del servidor encontró que las canciones sin audio ofrecían «Add to playlist» pero el servidor lo rechazaba; más hallazgos medios y bajos. Todo arreglado y cada ronda de arreglos re-revisada y re-auditada: **PASS** en cliente y servidor |
| tu base | migraciones `0024`, `0025` y `0026` aplicadas; tablas de playlists vacías; los CHECK de texto y los índices existen |
| api viva | con tu sesión: lista vacía 200; playlist inexistente 404; editar sin versión 428; nombre vacío y canción inexistente 422; Recently played 200; las filas de tu historial y de un álbum traen «Add to playlist» — **sin crear ninguna playlist** |
| builds | Windows abierta; APK instalado en el emulador, en Home con tu sesión |

No he creado ninguna playlist en tu base: **la primera la creas tú (prueba 1)**.
Todo el camino está probado contra la base de pruebas, no contra la tuya.

## 3. Lo que decidiste (resumen)

- Una canción puede estar **dos veces**, con aviso (D-175).
- Se añade **al final**; el orden lo pones tú arrastrando, y puedes **ordenar
  la vista** sin cambiar el orden guardado (D-176). La vista **se recuerda**
  en ese dispositivo (D-184).
- Se pueden añadir canciones **sin audio**, como el like (D-177); un resultado
  de YouTube Music **no** (D-178).
- Borrar pide confirmación (D-180). Abrir una playlist la **sincroniza** con
  el servidor (D-182). En escritorio se **arrastra en la tabla** (D-183).

## 4. Qué probar

En **Windows** y **Android**, con canciones reales de tu servidor
(*Thunderstruck*, *Highway to Hell*, *Maniac*).

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | **Crea** una playlist con nombre (móvil: Biblioteca → Playlists → Create; escritorio: «+» del sidebar) | aparece en el índice, en el sidebar, en la pestaña Playlists y en **Home** («Your playlists») |
| 2 | Desde el menú de una canción, **Add to playlist** → tu playlist | toast «Added to …»; la canción está dentro |
| 3 | Añade **la misma** canción otra vez | aviso «Already added»: **Add anyway** la deja dos veces; **Don't add** no cambia nada |
| 4 | En la hoja, **New playlist** | crea la playlist **con** la canción dentro |
| 5 | Añade una canción **sin audio** (página de un álbum del catálogo con canciones «Not on your server yet») | entra en la playlist con su estado; tocarla ofrece la descarga |
| 6 | En **Search**, un resultado de YouTube Music (sección «Not on your server yet») | **no** ofrece «Add to playlist» |
| 7 | **Edita**: cambia nombre y descripción y pulsa **Save** | se ve el nombre nuevo en todas partes |
| 8 | En el editor, **quita** una de las dos copias de la canción repetida | la otra se queda |
| 9 | **Reordena** (móvil: asa del editor; escritorio: arrastra la fila en la tabla), varias veces seguidas y rápido; y en el editor, quita una fila y pulsa **Save** enseguida | el orden y el nombre quedan como los dejaste, **sin** aviso de «changed somewhere else» |
| 10 | Abre la misma playlist en el **otro** dispositivo | mismo orden y mismo nombre |
| 11 | **Ordena la vista** por título (móvil: «Sort» sobre la lista; escritorio: clic en la cabecera «Title») y cierra y vuelve a abrir la app | la vista sigue por título; en el editor el orden es el tuyo; en escritorio no se puede arrastrar con la vista ordenada |
| 12 | Edita la misma playlist **en los dos dispositivos**: guarda en uno y después en el otro **sin reabrirla** | el segundo recibe el aviso «This playlist changed somewhere else» y ve la versión nueva |
| 13 | **Reproduce** desde la playlist | «Playing from <nombre>»; al contar, la escucha sale en History y la playlist en **Recently played** de Home; tras renombrarla, sale con el nombre nuevo |
| 14 | **Borra** una playlist (editor → Delete → confirma) | desaparece de todas partes, también de Recently played; volver atrás no la enseña |
| 15 | Si tienes un segundo usuario, entra con él | no ve ninguna playlist tuya |

## 5. Desviaciones que decides tú

1. **«Recientes»** ordena por **última modificación**, no por última
   reproducción (Spotify usa la reproducción).
2. **Topes**: nombre 100 caracteres, descripción 300, 10 000 canciones por
   playlist, 1 000 playlists por usuario.
3. **Borrar** no tiene todavía pantalla de recuperar: la playlist se guarda
   90 días en el servidor, pero restaurarla llega más adelante.
4. **Portada** con degradado e iniciales; el mosaico de cuatro carátulas,
   después.
5. La nota **«Drag to reprioritise»** de descargas está oculta hasta M14, y
   **«Download all»** sale deshabilitado hasta entonces.
6. El **«+»** del sidebar abre el formulario de nombre (el prototipo creaba la
   playlist al instante).
7. **Home**: en móvil «Your playlists» muestra las 10 primeras; en escritorio
   los atajos muestran todas.
8. **Your Library de escritorio**: órdenes «Recent» y «A–Z» (móvil tiene
   además «Recently added»).
9. El aviso de **cambio en otro sitio** sale aunque no estés en la pantalla de
   la playlist (por ejemplo, al añadir desde Home).

## 6. Límites conocidos, no los reportes

- **Tocar una fila** de la playlist reproduce **sólo esa canción**, no la
  playlist a partir de ella (era así antes de M9). «Play» y «Shuffle» sí
  reproducen la playlist, en el orden que ves.
- Con una canción **repetida** sonando, se resaltan **las dos** filas.
- Al arrastrar en escritorio la página **no se desplaza sola**; el aspecto de
  la fila arrastrada es el estándar, no uno diseñado.
- Si alguien cambia el nombre en otro dispositivo mientras tienes el editor
  abierto, los campos no se refrescan: guardar escribe lo que tú ves.
- Una playlist muy larga se carga entera de una vez (sin paginación).
- Sin carátulas todavía (iniciales).

## 7. Cómo lanzarlo

Ya tienes las dos abiertas. Si cierras Windows:

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

## 8. Lo que cierra M9

Que los quince puntos te salgan bien en las dos plataformas, tu decisión sobre
las desviaciones de §5 y tu **APROBADO**. Lo que arregle después de tu prueba
vuelve a revisión y auditoría antes del APROBADO.
