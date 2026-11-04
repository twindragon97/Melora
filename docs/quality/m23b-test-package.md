# M23b · Paquete de prueba: mixes Daily, Discovery y Deep Cuts, y Home real

Especificación `docs/specifications/m23b-generation.md` §14 (D-303 a D-310, ADR-0036). Tu servidor está en la 0047 (inmutable)
y reconstruido con el código final. **Lo he probado yo entero en el emulador y en escritorio**, como pediste; abajo está lo que
salió, los siete defectos que encontré y arreglé, y lo que queda para ti.

## Tu cuenta ahora

Volviste a vincular Last.fm el 2026-11-04 y el ciclo inicial publicó los cuatro mixes a 25 a las 08:45, en un solo turno (la
memoria de resoluciones ya estaba llena). Para ver el estado cuando quieras:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api melora personalization show --user joel
```

Y la app nueva: cierra la de escritorio si la tienes abierta y, desde `MeloraClient`:

```bash
$env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

En el móvil también hace falta la app nueva (`flutter run`).

## Forzar una regeneración (para cuando quieras volver a ver A7/A9)

Desde `MeloraServer`, una orden y luego la otra. Marcan tus mixes como vencidos; no borran nada y lo que suene no se corta:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml cp tools/m23b_forzar_regeneracion.sql postgres:/tmp/m23b.sql
```

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d melora -v usuario=joel -f /tmp/m23b.sql'
```

En menos de un minuto el worker publica la generación nueva de cada mix con lo que ya tiene resuelto, y luego crece un turno cada
5 minutos con lo que le falta resolver. Medido hoy: **los cuatro a 25 en unos 16 minutos**.

## Lo que he probado yo y cómo salió

En el emulador (móvil) y en Windows (escritorio), contra tu servidor:

| # | Resultado |
|---|---|
| A1 | Bien en las dos shells: «Made for you» con 2 Daily, Discovery y Deep Cuts, «Powered by Last.fm», sin «Riff Engine» ni «Just Landed». Las carátulas **no salían**: arreglado (defecto 1) |
| A2 | Bien: tarjetas y página de mix se actualizan solas al regenerar |
| A3 | Bien en las dos shells: sólo lectura, «Updated Tue, Nov 3», «Powered by Last.fm», sin «Save as playlist» |
| A4 | Bien: generar no pidió audio (186 trabajos antes y después de cuatro regeneraciones) |
| A5 | Descarga suelta y «Download all» (12 pistas de Deep Cuts) descargan, suenan y la página pasa sola a reproducible, tras arreglar el defecto 2 |
| A6 | **Tuyo: te gustan los mixes (2026-11-04).** Medido con historial: Discovery 0 de 25 de artistas que ya escuchas; Deep Cuts 25 de 25 de tus artistas; Daily 1 16 de 25; **Daily 2 5 de 25** (ver la pregunta de abajo) |
| A7 | Bien: reproduciendo desde un mix y regenerando, no se cortó |
| A8 | Bien: 4 filas en móvil y 5 en escritorio, primero las que suenan; «Because you played» no sale (ver abajo) |
| A9 | Bien tras arreglar el defecto 5: cuatro regeneraciones, pistas nuevas en cada una y **ningún artista por encima de su tope** (3, 3, 2, 1) |
| A10 | Bien: con el historial apagado siguió habiendo mixes, los cuatro a 25. Lo volví a encender y regeneré otra vez |
| A11 | Home pasa a «Personalise your Home» sin reiniciar, mixes borrados en el servidor, lo descargado sigue (200 trabajos). **Una página de mix abierta seguía enseñando el mix**: arreglado (defecto 7) |
| A12 | Bien: tras vincular tú, Home enseñó «Personalization warming up» y, al publicarse, los mixes aparecieron solos sin reiniciar. Los cuatro a 25, topes respetados, Discovery 0 de 25 conocidos, Deep Cuts 25 de 25 de tus artistas, Daily 2 5 de 25 |
| A13 | Bien, por la API y en el emulador, con un usuario de prueba sin Last.fm (`prueba_a13`, lo dejo creado): sólo «Personalise your Home», 0 mixes, nada tuyo, y **404 en tus cuatro mixes** |

## Defectos que encontré probando, todos arreglados, revisados y auditados

1. **Ninguna carátula en los mixes** (tarjetas, cabecera, filas): los mixes no daban sus carátulas al almacén de la app.
2. **Tras descargar desde un mix, la fila volvía a «Download»** hasta salir y entrar: la página no releía al acabar la descarga.
3. **Carátulas de un usuario podían colarse en la sesión del siguiente** si una respuesta llegaba tarde (lo encontró la revisión
   del arreglo 1).
4. **«Recommendations on Home» decía «Coming soon»** en la tarjeta de Last.fm aunque ya existe.
5. **Al regenerar, Daily 2 bajó de 25 a 19 y Deep Cuts a 12** y no volvían a crecer: las candidatas ya descartadas en el ciclo
   anterior ocupaban todos los huecos. Ahora se descuentan antes de planificar; medido después del arreglo, los cuatro a 25.
6. Una prueba del servidor y una corrección mía al arreglo 5 (una pista del catálogo sin duración en Last.fm se habría perdido).
7. **Una página de mix abierta seguía mostrando el mix tras desvincular**, en vez de «could not be found».

Y antes de hoy, midiendo en tu servidor: el primer turno real caía (faltaba la consulta de duración), el tope por artista no se
respetaba al crecer y el ciclo inicial no se cerraba con los mixes llenos.

## Medido por mí

**Pruebas.** Servidor: 5627 unitarias y de arquitectura, e integración completa **2220 pasadas y 1 omitida** sobre el código
final. App: **3607** pruebas y análisis limpio. `melora lastfm purge-data --yes` sale bien contra la base de pruebas.

**Revisión y auditoría:** `docs/quality/m23b-review-audit.md`. Todo lo escrito hoy, después de la séptima vuelta, ha pasado su
propia revisión y auditoría, también las correcciones de esas revisiones.

**Tu cuenta antes de desvincular** (código final, historial encendido; tras revincular salió igual):

| Qué | Resultado |
|---|---|
| Mixes | Los cuatro a 25, ciclo cerrado |
| Topes por artista | Respetados en las cuatro regeneraciones |
| Discovery | 0 de 25 de artistas que ya escuchas, 25 artistas distintos |
| Deep Cuts | 25 de 25 de tus artistas |
| Generar no descarga | 186 trabajos antes y después |
| Errores en el worker | 0 |

**Sin medir, y por qué:** «Because you played X» sale vacío **por regla**: pide 3 álbumes de 2 artistas distintos, y las pistas
que dan de alta los mixes no traen álbum. Aparecerá cuando descargues discos de esos artistas. El relleno por etiquetas: tu
cuenta no lo necesita; lo ejercita una prueba.

## Lo que necesito que decidas o sepas

- **Daily de grupos pequeños (A6).** Tu Daily 2 sale de un grupo con sólo 3 artistas semilla; con el tope de 3 por artista, como
  mucho 9 de 25 pueden ser de artistas que escuchas, y hoy salieron 5. La spec dice «Daily: mayoría conocidas». Me dijiste que lo
  decidirías al oírlo. **Decidido (D-311): se deja así.** **M23 APROBADO el 2026-11-04 (D-312).**
- **Discovery puede salir algo más corto al principio de una regeneración** (21 en vez de 25 en la simulación): los Daily se
  quedan antes con pistas que Discovery también quería. Llega a 25 resolviendo en los turnos siguientes. Lo acepté yo; si
  prefieres que Discovery tenga prioridad, es un cambio del orden de reparto.
- **Privacidad por inferencia.** Las pistas que dan de alta tus mixes entran en el catálogo compartido. En una instancia de 2-3
  usuarios, otro puede deducir algo de tus gustos. D-03 ya lo acepta para tus clics; aquí es automático y en volumen.
- **Un artista salió como «Iron Maiden - Topic»** (nombre de canal de YouTube) en el subtítulo de Discovery. Viene del camino
  común del catálogo, no de M23b; anotado en `improvements.md` §45.
- **Deep Cuts se va a repetir bastante de semana en semana:** con 16 semillas y tope 2 hay 32 pistas posibles en total.
- **Diferencias con el prototipo, sin diseño que seguir:** la insignia «New» no sale en escritorio; la cabecera del mix no muestra
  la duración total; la tarjeta de mix de escritorio usa las medidas de la de móvil.

**Decisiones mías, dichas como mías** (las puedes cambiar):

- Unidad de la duración por etiqueta; Daily con 15 conocidas y 10 adyacentes; exclusiones de Deep Cuts; sin distinguir variantes
  de una canción.
- Sin criterio de sesión para DM-27; la cola se recorre en dos pasadas; 40 candidatos por tanda, ahora sin contar las ya
  descartadas, y como mucho 3 rondas para descontarlas.
- Deep Cuts por debajo de 12 pistas no se publica; «New» dura 7 días; en «Because» manda el máximo entre Last.fm y lo escuchado.
- La regeneración va por mix vencido.
