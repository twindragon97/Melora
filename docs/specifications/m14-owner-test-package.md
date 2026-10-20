# M14 — Paquete de prueba del owner («Download all»)

> **Versión 2 (2026-10-20, tarde).** Arregla lo que encontraste en la primera prueba: la
> barra de progreso no se veía nunca y los estados saltaban (D-222, D-224). Las pruebas
> nuevas son las **20-27** (§4.2). El canal en tiempo real (SSE) es el **milestone
> siguiente**; esto es lo que se podía arreglar ya, con el sondeo.
>
> Lo que cambió, medido antes de tocar nada:
> - las filas de lista mandaban el progreso **siempre vacío**: ahora llevan el de tu
>   descarga, y el worker lo publica **cada 0,5 s o cada 1 %**;
> - la app preguntaba cada 10 s y una canción tarda 5-8 s: ahora pregunta **cada 2 s**
>   mientras algo se está bajando o va a empezar, y vuelve a 10 s si sólo hay cosas
>   esperando al tope diario;
> - las filas de un álbum de YouTube Music no recibían el estado del lote: ahora sí.
>
> Revisado y auditado entero también lo nuevo (Q1-Q3 y los arreglos QF1-QF4); servidor
> reconstruido y apps recompiladas y abiertas.

> Preparado el 2026-10-20. El árbol que pruebas está **revisado y auditado entero**,
> incluidos todos los arreglos posteriores a cada revisión (detalle en
> `docs/quality/m14-review.md`; restos menores en `docs/improvements.md` §27).

## 1. Lo que M14 añade, en una frase

**«Download all» de verdad.** En una playlist, un álbum, Liked Songs o un álbum de
YouTube Music, un botón baja todo lo que falta; el servidor lo sigue haciendo aunque
cierres la app, y la pantalla Downloads enseña lo que de verdad está pasando.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| servidor | unitarias y arquitectura **2532** verdes; integración entera **1128** verdes, 1 saltada (la de mutación de esquema), salida 0, sobre el código final |
| cliente | **1987** verdes (salida 0); `flutter analyze` limpio |
| revisión y auditoría | tres rondas. La primera bloqueó por varios fallos reales —el más grave: el `GET /me/downloads` nuevo habría **roto la app que tienes instalada**—; la segunda encontró que un 429 al identificar no frenaba el drenador y un bucle infinito en un caso raro. Todo arreglado; la última revisión y la última auditoría dan **PASS** |
| pruebas de los fallos graves | cada uno tiene su prueba de integración contra PostgreSQL, vista fallar antes del arreglo: cinco «Download all» a la vez, la carrera del tope diario entre un clic y el drenador, dos usuarios con listas cruzadas que se interbloquean, diez usuarios con la cuota llena que no dejan sin turno al undécimo, la playlist que no se bloquea mientras se crea el lote |
| tu base | migración **`0032`** aplicada (tablas de lotes) al reconstruir |
| drenador | **late** en tu `api`: activado, cada 5 s (medido en el servidor vivo, sin escribir nada) |
| api viva | reconstruidos `api` y `worker`; el código nuevo está dentro del contenedor; sin errores en los registros. Comprobado **sin escribir nada**: `/me/downloads` igual que antes, sus vistas `rows` y `summary` responden, Liked y tus playlists traen el botón y el resumen de 7 contadores, la previsualización funciona |
| builds | Windows y Android **recompiladas y abiertas** (Android en el emulador) |

## 3. Lo que decidiste (resumen)

- **D-216** «Download all» es de una vez: baja lo que falta **ahora**; lo que añadas
  después no entra solo.
- **D-217** Pulsarlo otra vez con el lote en marcha **se une** a ese lote (no crea otro).
- **D-218** El lote se ve y se cancela **en la propia lista** (el botón pasa a
  «Cancel download»); Downloads lo agrupa por estado, sin tarjetas de lote.
- **D-219** En un álbum de YouTube Music, si no cabe todo en tu tope diario, **avisa** y
  deja el resto para cuando se libere cupo.
- **D-220** Lo pendiente se ve en la lista y en Downloads, con el grupo nuevo
  **Needs your pick**.
- **D-221** El botón está en playlists, álbumes, Liked y álbumes de YouTube Music;
  **no** en artistas ni géneros.

## 4. Qué probar

> **Antes de empezar:** todo lo que tienes guardado ya está en tu servidor (Liked:
> 4 de 4). Para ver «Download all» trabajando necesitas una lista con canciones **sin
> descargar**: busca algo nuevo y añádelo a una playlist, dale like a canciones nuevas,
> o abre un **álbum de YouTube Music** desde Search (los álbumes externos casi siempre
> tienen canciones que no están en tu servidor).

| # | Haz esto | Deberías ver |
|---|---|---|
| 1 | Abre una playlist con canciones sin descargar y pulsa **Download all** | aviso «Missing tracks added to your downloads»; el botón pasa a **Cancel download**; las filas pasan a *Queued* / *Matching* / *Downloading* |
| 2 | Espera sin tocar nada | las filas avanzan solas hasta tener audio; cuando no queda nada, el botón vuelve a **Download all** |
| 3 | Repite 1 en otra lista y, con el lote en marcha, vuelve a la lista y mira el botón | sigue en **Cancel download** (no aparece un segundo «Download all») |
| 4 | Pulsa **Cancel download** | lo pendiente se para; las que ya bajaron se quedan; el botón vuelve a **Download all** |
| 5 | Pulsa **Download all** en una lista que ya está entera en tu servidor | aviso «Everything here is already on your server» y no pasa nada más |
| 6 | Haz lo mismo en **Liked Songs** (tras darle like a algo nuevo) | igual que 1-2 |
| 7 | Haz lo mismo en un **álbum de tu catálogo** | igual que 1-2 |
| 8 | Abre un **álbum de YouTube Music** con canciones que no tengas y pulsa **Download all** | si caben en tu tope diario, empieza sin preguntar y el botón pasa a **Cancel download**; las filas se van actualizando **una a una** según cada canción entra en tu servidor (al menos 6 s entre una y otra, por el ritmo con YouTube Music) |
| 9 | En un álbum de YouTube Music que **no quepa** en lo que te queda de tope hoy (si te ves cerca del tope tras varias descargas) | diálogo **«Daily download limit»**: «N songs will download now. The other M will start automatically as your daily limit frees up.» Con **Download** empiezan las de hoy; con **Cancel** no pasa nada |
| 10 | Pulsa **Download all** dos veces muy rápido | una sola petición: un solo aviso (y en álbum externo, un solo diálogo) |
| 11 | Abre **Downloads** con un lote en marcha | grupos *Downloading*, *Queued* (incluye las que se están identificando), *Needs your pick* y *Failed*; los números cuadran con las filas |
| 12 | En Downloads, una fila que **solo** está esperando dentro de un lote | **no** tiene ✕ de cancelar (se cancela con «Cancel download» de su lista); una descarga suelta sí lo tiene |
| 13 | Si aparece algo en **Needs your pick**, pulsa **Choose** | se abre la hoja de elegir versión (la de M12); al elegir, la fila sigue su camino |
| 14 | Si algo acaba en **Failed**, pulsa **Try again** | vuelve a la cola de verdad; si el servidor lo rechaza, sale un aviso |
| 15 | Mira el **contador** de Downloads (barra lateral en escritorio, pestaña en móvil) mientras baja un lote | cuenta lo que está bajando, en cola o identificándose; vuelve a 0 al acabar |
| 16 | Inicia un lote, **cierra la app** del todo, espera un par de minutos y vuelve a abrirla | el servidor siguió bajando sin la app |
| 17 | Abre la página de un **artista** o de un **género** | **no** hay botón «Download all» |
| 18 | Inicia un lote y vete enseguida a otra pantalla | el aviso sale igual y, al volver, la lista está al día |
| 19 | Cierra sesión y entra con otro usuario (si tienes uno de prueba) | no ves nada del lote ni de las descargas del otro |

### 4.2 Versión 2: progreso y estados

| # | Haz esto | Deberías ver |
|---|---|---|
| 20 | Pulsa **Download** en una sola canción de una lista | *Queued* un instante, luego **Downloading con la barra avanzando** (y el %), luego disponible |
| 21 | Pulsa **Download all** en una lista con varias canciones sin descargar | las canciones van de una en una: la que baja muestra la **barra moviéndose**, las demás *Queued*, y cada una pasa a disponible al acabar |
| 22 | Mira la pantalla **Downloads** durante 21 | la canción que baja tiene su barra y su %; los números de los grupos cambian según avanzan |
| 23 | **Download all** en un **álbum de YouTube Music** | las filas muestran *Matching* mientras se identifican, después *Downloading* con barra y por último disponibles; ninguna pasa de «nada» a disponible |
| 24 | En 23, pulsa **Cancel download** a mitad | las filas que esperaban dejan de mostrar su estado (vuelven a «no está en tu servidor» con su botón); las ya bajadas se quedan |
| 25 | Baja el tope diario a 2 (§7) y haz **Download all** en un álbum de YouTube Music con 3 o más canciones nuevas | tras el diálogo, las que caben bajan con barra; la que espera al tope se queda en *Queued* sin que la app se ponga a preguntar sin parar |
| 26 | Con una descarga en marcha, manda la app a segundo plano (móvil) o minimiza (escritorio) y vuelve | al volver, el estado está al día enseguida |
| 27 | Abre la misma lista en el escritorio y en el móvil a la vez | ambos muestran la misma canción bajando con su barra |

## 5. Desviaciones que decides tú

Son decisiones mías, tomadas mirando primero cómo lo hace Spotify; dime si alguna no
te convence.

1. **No se cancela canción a canción dentro de un lote.** Spotify activa o desactiva la
   descarga de la lista entera; aquí igual: una fila que solo espera en un lote no
   tiene ✕, se cancela con «Cancel download». Las descargas sueltas sí la tienen.
2. **En móvil, «Cancel download» es un botón ✕** del mismo tamaño que el ⤓ del prototipo
   (el texto sale al mantenerlo pulsado). El prototipo no tiene estado de cancelar.
3. **Una canción que espera al tope diario se ve como «Queued»** aunque la espera sea
   de horas: los prototipos no tienen un estado «esperando cupo».
4. **El contador incluye las que se están identificando** (además de las que bajan y
   las de la cola), para que cuadre con el grupo *Queued* de Downloads.
5. **Techo de 10 000 canciones por lote** (el mismo que el de una playlist y el límite de
   descargas por dispositivo de Spotify). En Liked por encima, se toman las 10 000 más
   recientes.
6. **Textos propios, revisables**: el diálogo del tope («Daily download limit»…), el aviso
   «Everything here is already on your server» y «Cancel download».
7. **Ocultos en Downloads hasta M16**: «Drag to reprioritise», «Pause all», «Clear
   finished» y las tarjetas «Speed» y «Server free space» de escritorio.
8. **Con el tope lleno, las canciones empiezan en el orden de la lista**, pero el orden
   real de descarga lo decide el worker uno a uno hasta M15 (reordenar es M15).

## 6. Límites conocidos, no los reportes

- **Sin carátulas** en las filas de Downloads de canciones de tu catálogo: el catálogo
  todavía no tiene fuente de carátulas (no es de M14).
- **Sin barra de progreso del lote** en la cabecera de la lista: es M16. El recuadro
  enseña contadores.
- **El servidor ejecuta una sola réplica de `api`**: el ritmo con YouTube Music y el freno
  ante un 429 viven en su memoria (documentado; compartirlo es una mejora).
- Un lote creado y terminado se borra a los **30 días**.
- **Hasta el canal en tiempo real**, la barra avanza a saltos de ~2 s (lo que tarda la
  app en volver a preguntar), no de forma continua.
- Una app **antigua** (la de antes de hoy) pintaría porcentajes absurdos («4200 %») en
  las filas que bajan: usa las recién compiladas.
- En un **álbum de YouTube Music**, las filas que aún esperan **no** cambian a «Matching»
  al pulsar Download all: la página no se vuelve a pedir al proveedor (para no gastar su
  cupo) y cada fila se actualiza cuando su canción entra en tu servidor. Las que esperan
  al tope diario siguen igual en esa página hasta que les toca. En Downloads sí se ven.

## 7. Antes de probar

Servidor en `http://localhost:8000` (Windows) y `http://10.0.2.2:8000` (emulador), con
tu usuario de siempre. No hace falta reiniciar nada: `api` y `worker` ya están
reconstruidos y las dos apps abiertas.

**Para la prueba 9 (diálogo del tope diario).** Con el tope por defecto (100 al día) es
casi imposible llegar. Bájalo un rato:

1. Añade a tu `.env` (en `MeloraServer`) la línea `MELORA_SEARCH_RESULT_DAILY_CAP=2`.
2. Reinicia el `api`:

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer; docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d api
```

3. Abre un álbum de YouTube Music con **3 o más** canciones que no tengas y pulsa
   **Download all**: debe salir el diálogo con «2 songs will download now…». (Si ya
   descargaste resultados de búsqueda hoy, el número será menor.)
4. Al acabar, **quita** esa línea del `.env` y repite el comando del paso 2.

## 8. Lo que cierra M14

Tu **APROBADO** tras probar. Si encuentras algo, lo arreglo y ese código vuelve a pasar
por revisión y auditoría antes de pedírtelo otra vez.
