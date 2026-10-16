# M8 — Paquete de prueba del owner

> Preparado el 2026-10-17. El árbol que pruebas está revisado y auditado entero
> (`docs/specifications/m8-library.md` §7).

## 1. Lo que M8 añade, en una frase

**Melora recuerda lo que escuchas, solo para ti.** La biblioteca deja de ser
atrezo: History muestra tus últimos 30 días y Home tus álbumes y artistas
recientes. Hay sesión privada para escuchar sin dejar rastro.

## 2. Lo que ya está comprobado por mí

| qué | resultado |
|---|---|
| servidor (unitarias y arquitectura) | 1680 verdes |
| integración del servidor | 825 verdes sobre el código final del servidor |
| cliente | 1273 verdes |
| tu base | migración `0023_listen` aplicada; la tabla del historial existe y está vacía |
| api viva | una escucha que no cuenta responde `not_counted` sin guardar nada; una hora sin zona, 422; History y Recently played, 200 vacíos |
| builds | Windows abierta; APK instalado limpio en el emulador, en la pantalla de inicio |

No he escrito ninguna escucha en tu base: tu historial empieza vacío. **La
primera escucha real contra tu servidor la haces tú (prueba 1)**: el camino
completo (guardar ⇒ History ⇒ Recently played) está probado contra la base de
pruebas, no contra la tuya.

## 3. Qué cuenta como escucha (tus decisiones)

- Una canción de **más de 30 s** escuchada **la mitad o 4 minutos**, lo que
  llegue antes (D-167, criterio de Last.fm).
- Cuenta **en cuanto llega a ese punto**, aunque cierres la app después
  (D-174, como Spotify).
- Saltar hacia delante no suma tiempo: hay que escucharla de verdad.
- Si la repites («repetir una»), cada vuelta es una escucha.

## 4. Qué probar

En **Windows** y **Android**, con canciones reales de tu servidor
(*Thunderstruck*, *Highway to Hell*, *Maniac*).

| # | Qué haces | Qué tiene que pasar |
|---|---|---|
| 1 | Escucha una canción **más de la mitad** | aparece en **History** bajo «Today», y su álbum en **Recently played** de Home |
| 2 | Escucha otra y **sáltala a los 10 s** | no aparece |
| 3 | Adelanta una canción hasta el final con la barra | no aparece (no se escuchó) |
| 4 | Escucha en un dispositivo y mira el otro | sale también en el otro (es tu historial, en el servidor) |
| 5 | Toca una canción de History | suena |
| 6 | En **Home**, estante «Recently played», toca un álbum o un artista | abre su página del catálogo (no la de «This artist could not be found») |
| 6b | Con una canción sonando, **Go to artist** del panel derecho (escritorio) o del menú de la canción | abre la página real del artista |
| 7 | **Privacy → Private session**, actívala y escucha una canción entera | no aparece en History; ves un **candado** en tu avatar |
| 8 | Con la sesión privada activa en un dispositivo, escucha en **el otro** | en el otro **sí** cuenta (la sesión privada es de cada dispositivo, D-173) |
| 9 | Cierra y vuelve a abrir la app | la sesión privada está **apagada** (D-172); sin candado |
| 10 | Biblioteca | Liked songs, Albums, Artists y Playlists salen con **0** y su vacío; **Catalogue sigue** |
| 11 | Si tienes un segundo usuario, entra con él | no ve nada de tu historial |

## 5. Desviaciones que decides tú

1. **Privacy**: «Private session» sustituye a «Keep listening history» y ya no
   está «Clear my history» (D-171). Subtítulos propios: «Hide what you play on
   this device for 6 hours» y, activa, «Ends at HH:MM».
2. **Candado** sobre tu avatar mientras la sesión privada está activa (Home en
   móvil, barra de título en escritorio): diseño propio, el prototipo no lo tiene.
3. **Grupos del historial**: Today, Yesterday, «Earlier this week» (semana de
   lunes a domingo) y después un grupo por día con su fecha («Mon, Oct 5»).
4. **History**: al final de la lista, un botón «Load more» en vez de carga
   automática al bajar.
5. **Home**: el estante «Because you played» desaparece hasta que haya
   recomendaciones de verdad (M23); el botón «Resume» de escritorio solo sale si
   hay una canción cargada.
6. **Artistas en Recently played**: tarjeta redonda con «Artist» de subtítulo.

## 6. Límites conocidos, no los reportes

- Si activas la sesión privada cuando la canción **ya contó** (pasada la
  mitad), esa canción se queda en el historial (D-174). Activarla **antes** de
  la mitad la deja fuera.
- Una canción añadida a mano a la cola cuenta con el álbum o artista de lo que
  estaba sonando.
- Sin red, las escuchas esperan en el dispositivo y se envían al volver; el
  reintento puede tardar hasta 15 minutos.
- History muestra 30 días; el servidor guarda todo (D-168) y no se puede borrar
  (D-169).
- Sin carátulas todavía (iniciales).
- La página de un artista del catálogo todavía no lista sus canciones
  (anterior a M8).
- La pestaña **Albums** de la biblioteca es la de álbumes **guardados** (llega en
  M10): sale vacía; «Recent» y «A–Z» sólo ordenan esa lista. Lo que escuchaste
  está en «Recently played» de Home.
- «Playing from» desde una página de álbum externo o de género no lleva a
  ningún sitio útil (anterior a M8, anotado).

## 7. Cómo lanzarlo

Ya tienes las dos abiertas. Si cierras Windows:

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

## 8. Lo que cierra M8

Que los once puntos te salgan bien en las dos plataformas, tu decisión sobre las
desviaciones de §5 y tu **APROBADO**. Lo que arregle después de tu prueba vuelve
a revisión y auditoría antes del APROBADO.
