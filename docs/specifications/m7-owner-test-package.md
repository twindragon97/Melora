# M7 — Paquete de prueba del owner

> Preparado el 2026-10-15. El árbol que pruebas es el revisado y auditado
> entero (`m7-search.md` §5.2, última vuelta PASS en `45ec1c1` y `9a82036`).

## 1. Lo que M7 añade, en una frase

**La búsqueda es de verdad.** Antes era atrezo; ahora busca mientras escribes
en tu servidor **y** en YouTube Music, separa lo que ya tienes de lo que no, y
deja descargar desde el resultado.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| batería del servidor (unitarias + arquitectura) | 1463 verdes |
| batería completa del servidor, sobre el último commit de código (`9a82036`) | 2266 verdes, 4 omitidas |
| batería del cliente | 1133 verdes, `flutter analyze` limpio |
| imagen de Docker | reconstruida con el último commit; `api` y `worker` arriba |
| migraciones en tu base | en `0022_catalog_insert_grant`; índice único de grabación y los tres de búsqueda sin acentos, presentes |
| api viva | «Thunderstruck»: 1 canción en tu servidor, 19 fuera, YouTube Music `ok`; página de artista externo 200; Rock 50 filas |
| builds | APK release y Windows release, compilados |

**El primer Download lo dejo para ti**: escribe en tu catálogo compartido y
cuenta 1 de los 100 diarios.

## 3. Qué probar

En **Windows** y **Android**. Usa canciones reales (*Thunderstruck*,
*Highway to Hell*), no las ficticias del catálogo.

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Escribe «thu» poco a poco | los resultados aparecen mientras escribes: con «thu» ya sale *Thunderstruck* |
| 2 | Busca «Thunderstruck» | dos bloques: **On your server** (la tuya) y **Not on your server yet** (las de YouTube Music) |
| 3 | Cambia de chip: All, Songs, Artists, Albums | cada chip filtra; no sale «No results» mientras carga |
| 4 | Abre un **artista** y un **álbum** de YouTube Music | se rellenan con datos del proveedor; seguir y «play all» no aparecen (todavía no son tuyos) |
| 5 | Abre **Rock**, **Metal** y **Classics** | una lista de canciones de YouTube Music; sin duración (es lo que da el proveedor) |
| 6 | En una canción de «Not on your server yet», pulsa **Download** | aviso de descarga empezada y la fila lo refleja **sin moverse**; si **repites la búsqueda**, ya sale en **On your server** (descargándose), y cuando termina se puede reproducir |
| 7 | Busca algo y pulsa Intro, o abre un resultado | queda en **recientes**; × quita una, **Clear** todas; las recientes se ven igual en el otro dispositivo |
| 8 | Si una descarga pide elegir versión (**Needs your pick**) | eliges una y sigue; si esa versión ya la tiene otra canción, lo dice y la quita de la lista |
| 9 | Cierra sesión y entra con otro usuario (si tienes uno) | no ve las recientes, descargas ni avisos del anterior |

## 4. Desviaciones que decides tú

Cosas que hice sin prototipo ni respuesta tuya. Dime si te valen:

1. **YouTube Music no responde**: el bloque externo dice que el proveedor no
   está disponible ahora (texto propio).
2. En **escritorio**, en las recientes, la **×** sustituye al chevron del
   prototipo.
3. Página de **artista externo** sin oyentes mensuales: queda una línea vacía
   bajo el nombre.
4. Textos de **Needs your pick** para versión ocupada, caducada, descartada y
   ya elegida (propios).
5. Mensajes del Download externo, incluido **«Download started · título»** y
   los de límite («today's limit», «too fast»).
6. **Download no aparece** si tu usuario no tiene permiso de descargas.
7. El selector de estado simulado de Ajustes **ya no afecta** a la búsqueda
   (ahora es real).
8. Con una sola versión y la recarga fallida, el aviso es el de «caducada /
   vuelve a pulsar Download», no el del choque.

## 5. Límites conocidos, no los reportes

- Sin carátulas en los resultados externos; sin «Top result» (fiel a D-159).
- Las filas de géneros no tienen duración.
- 100 descargas desde búsqueda al día y 10 por minuto, por usuario.
- YouTube Music a veces no responde: vuelve a intentar.
- Sin red, si borras dos recientes a la vez el orden puede cambiar hasta la
  siguiente carga (`docs/improvements.md` §21).

## 6. Cómo lanzarlo

Servidor ya arrancado. Son builds **release**: si hasta ahora usabas `flutter run` (debug), puede pedirte iniciar sesión otra vez; no es un fallo. Windows (cierra antes la app si la tienes abierta):

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

Android: arranca el emulador y reinstala limpio (borra los datos de la build
anterior):

```powershell
& "$env:LOCALAPPDATA\Android\Sdk\emulator\emulator.exe" -avd Pixel_10_Pro
```

```powershell
adb uninstall io.melora.melora_client; adb install "C:\Users\Joel\Documents\Melora\MeloraClient\build\app\outputs\flutter-apk\app-release.apk"
```

## 7. Lo que cierra M7

Que los nueve puntos te salgan bien en las dos plataformas, tu decisión sobre
las desviaciones de §4 y tu **APROBADO**. Lo que arregle después de tu prueba
vuelve a revisión y auditoría antes del APROBADO.

## 8. Re-prueba tras tu caso de *Maniac* (2026-10-15)

Tu prueba encontró dos cosas, y las dos han cambiado código: lo que aprobaste
antes no es lo de ahora, así que hay que volver a mirar esto (es corto).

**Qué cambió:**

1. **La fila sigue su descarga en vivo** (D-161). Ya no se queda en «Queued»:
   pasa sola a «descargando» y a disponible mientras miras la página. La espera
   de un reintento se ve igual que «en cola», como en Spotify
   (`docs/discovery/download-progress-research.md`). Si cancelas la descarga
   desde Descargas, la fila vuelve a «Download» y puedes pedirla otra vez.
2. **yt-dlp tenía un fallo de verdad**: corría **sin runtime de JavaScript**,
   así que no resolvía los retos de YouTube (lo más probable detrás de tu 403).
   Ahora lleva Deno y `yt-dlp-ejs` en la imagen; medido en el worker: «JS
   runtimes: deno-2.9.7», sin el aviso.
3. **yt-dlp se actualiza solo** (D-160): al arrancar el worker y cada 24 h
   instala la última estable de PyPI, la prueba con una simulación y sólo
   entonces la usa; si algo falla, sigue con la que ya funcionaba. Medido: la
   pasada al arrancar consulta PyPI y no hace nada porque la imagen ya trae la
   última (2026.8.19); una instalación forzada a mano **con el código final**, en un directorio de
   prueba que no toca el de verdad, instaló, pasó la prueba y conmutó. Para apagarlo: `MELORA_YTDLP_AUTO_UPDATE=false` en tu `.env` y
   reiniciar el worker.

**Qué probar:**

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Download en una canción de «Not on your server yet» y te quedas en la página | la fila pasa sola de en cola a descargando y a disponible, sin repetir la búsqueda |
| 2 | Lo mismo desde la página de un álbum o artista externo (tu caso de *Maniac*) | igual que el 1 |
| 3 | Pide una y cancélala desde Descargas | la fila vuelve a «Download» y puedes pedirla otra vez |
| 4 | Varias descargas seguidas, como hiciste con AC/DC y *Maniac* | deberían salir sin el bloqueo de antes; si alguna espera, la fila se queda en «en cola» y acaba sola |

**Medido por mí sobre el último commit:** servidor (unitarias y arquitectura)
1586 verdes; batería de integración entera 806 verdes con el actualizador ya
enganchado; cliente 1142 verdes. Revisión y auditoría en PASS sobre todo lo
nuevo (`cf85aae`…`a437ba5`), con los restos menores en
`docs/improvements.md` §22.

**Dos avisos más:**

- **Reinicié el worker varias veces** mientras arreglaba esto. Comprobado después:
  ninguna descarga quedó atascada (7 disponibles y 1 cancelada).
- **La prueba de humo usa el vídeo de *Maniac*** (`rxCtD4Dc-yY`). Si YouTube lo
  retirara algún día, las actualizaciones se pararían (las descargas seguirían
  con la versión activa) y el log diría `smoke_failed`. Se cambia con
  `MELORA_YTDLP_SMOKE_VIDEO_ID` en tu `.env`.

**Si una descarga se queda esperando:** no es un fallo de la app. Es el
reintento automático cuando YouTube pide bajar el ritmo (5 minutos como
mínimo), y la fila termina sola.

## 9. Re-prueba tras tus dos defectos de Windows (2026-10-15)

**1. Thunderstruck salía para descargar dentro de *The Razors Edge*.** Causa
medida: en YouTube Music la canción tiene dos vídeos, el de audio (el que
tienes) y el videoclip, y la página del álbum listaba el videoclip. Ahora la
página del álbum usa la lista de audio del álbum (ADR-0021). Medido contra tu
api: *Thunderstruck* sale como tuya en ese álbum. Y por tu decisión **D-162**,
si a una descarga le llega un videoclip, se rechaza con «Only the audio version
of a song can be downloaded»: así no se pueden crear canciones duplicadas.

**2. Al terminar una descarga, la canción no pasaba a «On your server».** Ahora,
cuando una descarga termina, la lista que estás viendo (búsqueda, álbum, artista
o género) se recarga sola, y la canción pasa a «On your server» y se puede
reproducir. Si descargas varias seguidas, se agrupan en una sola recarga.

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Busca «Thunderstruck» ⇒ chip Albums ⇒ *The Razors Edge* | *Thunderstruck* sale como tuya y se reproduce |
| 2 | Lo mismo desde la página de AC/DC ⇒ *The Razors Edge* | igual |
| 3 | Download de una canción desde la búsqueda y espera | al terminar pasa sola a «On your server» y se reproduce, sin refrescar |
| 4 | Lo mismo desde la página de un álbum que no tengas | igual |

Ya puedes volver a descargar desde álbumes y artistas.

**Medido por mí:** servidor 1618 verdes y cliente 1158 sobre el último commit;
integración 808 justo antes de unos retoques de formato (las pruebas nuevas,
repetidas después, en verde). Revisión y auditoría en PASS sobre todo lo nuevo,
con restos menores en `docs/improvements.md` §23. Reinicié la api y el worker
al reconstruir: comprobado después, ninguna descarga quedó atascada. Docker reconstruido; la app de
Windows está abierta con la build nueva y el APK instalado limpio en el
emulador, en la pantalla de inicio.

**Conocido:** si el proveedor está limitado justo cuando termina una descarga,
la recarga se descarta: **repite la búsqueda o vuelve a abrir la página** y
saldrá en «On your server». No es una regresión.
