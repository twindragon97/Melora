# M23b · Paquete de prueba: mixes Daily, Discovery y Deep Cuts, y Home real

Especificación `docs/specifications/m23b-generation.md` §14 (D-303 a D-310, ADR-0036). **Tu servidor ya está reconstruido y en
la 0047**, que desde hoy es inmutable. Tus cuatro mixes ya existen: los generó el servidor mientras yo medía, de 14:12 a 16:07.

## Antes de empezar: dos cosas que debes saber

1. **Los mixes que tienes ahora se generaron con dos defectos que encontré midiendo y ya están arreglados.** Al crecer turno a
   turno no respetaban el tope por artista: el Daily 1 tiene 6 pistas de un mismo artista, el Daily 2 tiene 5 y Deep Cuts 7, cuando
   los topes son 3, 3 y 2. **Por eso el primer paso es forzar la regeneración**, para que veas mixes hechos con el código final.
2. **Pregunta de producto, al principio porque cambia lo que vas a juzgar en A6.** Tu Daily 2 sale de un grupo con sólo 3
   artistas semilla. Con el tope de 3 pistas por artista, **como mucho 9 de sus 25 pistas pueden ser de artistas que ya
   escuchas**; el resto son adyacentes. Hoy tiene 9 de 25. La spec dice «Daily: mayoría conocidas». No es un fallo de código, es
   una consecuencia del diseño con grupos pequeños. Te lo pregunto cuando lo hayas visto (ver «Lo que necesito que decidas»).

## Paso 0: forzar la regeneración

Desde `MeloraServer`, una orden y luego la otra. Marcan tus mixes como vencidos; no borran nada y lo que suene no se corta:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml cp tools/m23b_forzar_regeneracion.sql postgres:/tmp/m23b.sql
```

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d melora -v usuario=joel -f /tmp/m23b.sql'
```

En medio minuto el worker empieza una regeneración. Cada mix necesita 12 pistas para publicar su generación nueva, y luego
crece por el final cada 5 minutos. Calcula **entre 30 y 60 minutos** hasta tenerlos llenos. Para ver cómo va:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api melora personalization show --user joel
```

La línea `mixes:` dice cuántas pistas tiene cada uno. Cuando diga `demand none`, el ciclo ha terminado; que al lado ponga
`last_outcome no_candidates` es lo normal en un ciclo cerrado, no un error.

Después, la app nueva. Cierra la de escritorio si la tienes abierta y, desde `MeloraClient`:

```bash
$env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

En el móvil también hace falta la app nueva (`flutter run`).

## Qué cambia para ti

- **Home tiene «Made for you» real:** hasta 6 Daily (tú tienes 2), Discovery y Deep Cuts, con «Powered by Last.fm».
- **Cada mix abre una página de sólo lectura** con fecha de actualización, sin «Save as playlist» y sin edición.
- **La mayoría de las filas de Discovery y Deep Cuts son Download:** el servidor encuentra la canción en YouTube Music y la da de
  alta en el catálogo, pero **no descarga audio** hasta que tú lo pides.
- **Quick picks** con canciones de tu catálogo, y **«Because you played X»** cuando hay material (hoy no lo hay, ver abajo).
- **Se regeneran solos:** los Daily cada día y Discovery y Deep Cuts cada semana, con pistas distintas mientras queden.

## Medido por mí

**Pruebas.** Servidor: 5613 unitarias y de arquitectura; integración completa sobre el commit final, **2218 pasadas y 1 omitida**, los 8 trozos con salida 0.
`melora lastfm purge-data --yes` ejecutado de verdad contra la base de pruebas: sale con 0 y escribe la auditoría. Como la base estaba casi vacía tras la batería, los recuentos con datos (duraciones incluidas) los fija la prueba de integración de la purga.
App: 3597 pruebas y análisis limpio (la app no cambia desde entonces).

**Tu cuenta, hoy, con el código final desplegado** (sólo lecturas en tu base):

| Qué | Resultado |
|---|---|
| Mixes | Daily 1 y 2, Discovery y Deep Cuts, **25 pistas cada uno**; ciclo cerrado (`demand none`) |
| **Discovery** | **0 de 25** de artistas que ya escuchas. Tope por artista (2) respetado |
| **Deep Cuts** | 25 de 25 de tus artistas; 3 son canciones que ya conocías, que la spec permite (sólo excluye las que has oído 3 veces o más) |
| Daily 1 | 18 de 25 de tus artistas, 16 canciones que ya conoces |
| Daily 2 | 9 de 25 de tus artistas (ver la pregunta de arriba) |
| **Generar no descarga nada** (A4) | Trabajos de descarga: **186 antes y 186 después** |
| Catálogo compartido | De 221 a 367 pistas: 146 que dieron de alta los mixes |
| Resoluciones en YouTube Music | 193 entre 14:11 y 16:02: 147 encontradas, 26 descartadas por poca confianza, 20 sin resultado. Unas 90 por hora, por debajo de las 120/h del presupuesto |
| Duraciones de Last.fm (`track.getInfo`) | 181 pedidas, 16 sin duración (**9 %**, frente al ~10 % que midió S0). Otras 282 vinieron gratis con las etiquetas |
| Errores en el worker | **0** en las últimas 4 horas con el código final |
| Ninguna llamada a Last.fm desde el generador | Lo fija una prueba de arquitectura |

**Llamadas a YouTube Music por resolución:** no las cuento una a una (no hay registro de cada llamada). Por el código, una
resolución hace la búsqueda, hasta 5 consultas de duración si los resultados vienen sin ella, los detalles y, a veces, el crédito
del artista. S0 midió la media real (`mediciones-m23b.md`).

**Rutas que pintan las pantallas,** con tu usuario: lista de mixes, cada mix (25 filas, todas con carátula), un mix que no existe
(404), Home (Quick picks 10) y escuchadas recientemente, todas en 200.

**Sin medir en tu cuenta, y por qué:**

- **La regeneración real.** Tu cuenta no salió hoy del ciclo inicial; la regeneración está probada sólo en la base de pruebas. El
  Paso 0 es la primera vez que corre de verdad, y por eso **A7 y A9 son lo más importante de este paquete**.
- **El relleno por etiquetas.** Tu cuenta no lo necesita (tiene material de sobra). Lo ejercita una prueba con una cuenta corta.
- **«Because you played X».** Sale vacío **por regla, no por fallo**: pide 3 álbumes del catálogo de 2 artistas distintos entre el
  artista elegido y sus similares, y las pistas que dan de alta los mixes no traen álbum. Aparecerá cuando descargues discos de
  esos artistas.

## Defectos encontrados al medir en tu servidor

Las pruebas no los veían porque usan un YouTube Music simulado o porque el fallo sólo aparece entre turnos. Los tres están
arreglados, revisados y auditados:

1. **El primer turno real caía** con un error: al envoltorio de YouTube Music del worker le faltaba la consulta de duración. Hay
   una prueba nueva que obliga a cubrir todas.
2. **El tope por artista no se respetaba al crecer un mix.** Es lo que deja los mixes de ahora con 5, 6 y 7 pistas de un artista.
3. **El ciclo inicial no se daba por cerrado con los mixes llenos** y siguió resolviendo durante unas dos horas (de 14:12 a 16:07)
   hasta que se cerró solo. Gastó presupuesto de YouTube Music, pero no rompió nada.

## Revisión y auditoría

Informe en `docs/quality/m23b-review-audit.md`, siete vueltas. La última revisión y la última auditoría dan PASS sobre el código
que tienes desplegado. Lo que queda abierto, con su motivo, está en `docs/improvements.md` §45.

## Lo que tienes que probar

En móvil y escritorio, salvo donde se diga.

| # | Haz esto | Debe pasar |
|---|---|---|
| A1 | Tras el Paso 0, abre Home | «Made for you» con 2 Daily, Discovery y Deep Cuts. «Powered by Last.fm». Sin «Riff Engine» ni «Just Landed». Sin tarjeta de espera. Compara las tarjetas con el prototipo |
| A2 | Mira Home varias veces mientras se regenera | Las tarjetas se actualizan solas, sin reiniciar la app |
| A3 | Abre un Daily | Página de sólo lectura, «Updated <fecha>», «Powered by Last.fm», sin «Save as playlist». No se puede editar |
| A4 | Abre la pantalla de descargas | Igual que antes: generar no ha pedido audio |
| A5 | Pulsa Download en una fila, y luego «Download all» en otro mix | Se descarga, suena y la fila queda en su estado correcto |
| **A6** | **Lo que buscas: artistas y canciones nuevos de tu estilo.** Escucha o mira Discovery, luego Deep Cuts y los Daily | **Discovery:** ningún artista que ya escuches, y de tu estilo. **Anota cuántos de los 25 te encajan**: es el dato con el que se calibra. **Deep Cuts:** canciones de tus artistas que no conocías. **Daily:** de un mismo estilo. Si Discovery te parece ajeno a tu estilo, **es un fallo de aceptación** aunque todo lo demás esté bien |
| **A7** | Reproduce desde un mix y, mientras suena, ejecuta el Paso 0 | No se corta lo que suena |
| A8 | Mira Quick picks en las dos shells | 4 filas en móvil y 5 en escritorio, primero las que suenan. «Because you played» no sale (ver arriba) |
| **A9** | Tras el Paso 0, compara cada mix con lo que tenía antes | Pistas distintas, **y ningún artista por encima de su tope**: 3 en un Daily, 2 en Discovery y Deep Cuts |
| A10 | Apaga `Use my history for recommendations` y vuelve a ejecutar el Paso 0 | Sigue habiendo mixes, hechos con lo de Last.fm |
| A11 | Desvincula Last.fm | Mixes y secciones fuera, sin reiniciar; «Personalise your Home». Un enlace viejo de mix: «could not be found». Lo descargado sigue en tu biblioteca |
| A12 | Vuelve a vincular | Vuelve la tarjeta de espera y, después, los mixes |
| A13 | Entra con otro usuario sin Last.fm | Ni mixes ni secciones, y nada tuyo |

## Lo que necesito que decidas o sepas

- **Daily de grupos pequeños (A6).** ¿Te vale que un Daily de un grupo con pocos artistas sea sobre todo de adyacentes, o prefieres
  otra cosa? Por ejemplo, subir el tope por artista sólo en esos Daily, o no publicar un Daily de un grupo con menos de N artistas.
- **Privacidad por inferencia.** Las pistas que dan de alta tus mixes entran en el catálogo compartido. En una instancia de 2-3
  usuarios, otro puede deducir algo de tus gustos. D-03 ya lo acepta para tus clics; aquí es automático y en volumen.
- **Diferencias con el prototipo, sin diseño que seguir:** la insignia «New» no sale en escritorio; la cabecera del mix no muestra
  la duración total; la tarjeta de mix de escritorio usa las medidas de la de móvil.

**Decisiones mías, dichas como mías** (las puedes cambiar):

- Unidad de la duración por etiqueta; Daily con 15 conocidas y 10 adyacentes; exclusiones de Deep Cuts; sin distinguir variantes
  de una canción.
- Sin criterio de sesión para DM-27; la cola se recorre en dos pasadas; 40 candidatos por tanda.
- Deep Cuts por debajo de 12 pistas no se publica; «New» dura 7 días; en «Because» manda el máximo entre Last.fm y lo escuchado.
- La regeneración va por mix vencido.
