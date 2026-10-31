# M23a · Paquete de prueba: señales de Last.fm, sin mixes visibles

Especificación `docs/specifications/m23a-signals.md` §14 (D-303, D-304). **El servidor ya está reconstruido y en la 0046.** Esta entrega
no enseña ningún mix: el servidor lee tu Last.fm y calcula si hay datos suficientes, y las pantallas casi no cambian. Los mixes llegan
en M23b.

## Antes de empezar

Cierra la app de escritorio que tengas abierta. Después, desde `MeloraClient`:

```bash
$env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

Para los pasos 2 y 6 necesitas también el móvil con la app nueva (`flutter run`).

El informe de los pasos 4 a 7 se pide así, desde `MeloraServer`:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api melora personalization show --user joel
```

## Qué cambia para ti

- **El servidor lee tu Last.fm cada cierto tiempo,** sin que abras nada. Ninguna pantalla llama a Last.fm.
- **`Use my history for recommendations` se guarda en el servidor,** y por eso te sigue a cualquier aparato.
- **La tarjeta de Home responde a datos reales.** Sigue sin haber mixes: el servidor nunca publica `ready` en esta entrega.
- **Desvincular Last.fm borra las señales guardadas.** Volver a vincular las recupera en unos minutos.

## Medido por mí

- **Servidor:** 5186 pruebas unitarias y de arquitectura; 2027 de integración y 1 omitida.
- **App:** 3510 pruebas y análisis limpio.
- **Tu cuenta real, escenario A1:** a los 2 minutos de reconstruir ya había terminado el barrido, y a los 9 no había errores en el
  registro del `worker`.
  - 21 artistas en total y 61 canciones que te gustan, que coinciden con tu perfil.
  - Las 7 lecturas en `ok` y cobertura del 100 %.
  - El motor dice `ready` y lo publicado es `warming / generation_not_available`, como debe ser.
- **Ninguna ruta de pantalla llama a Last.fm:** lo comprueba una prueba de arquitectura.
- **Un 29 simulado:** baja la tasa, abre el disyuntor, no suma fallo y no se pierde ningún scrobble.
- **Aislamiento entre usuarios:** pruebas y revisión, sin hallazgos.

**Sin medir, y por qué:**

- **Una cuenta real con cero señales:** no tengo ninguna. Está cubierta sólo con respuestas simuladas. El usuario desconocido sí se midió
  con tu script.
- **Un 29 real de Last.fm:** no lo voy a provocar a propósito.
- **Perfil privado:** tu prueba dio una salida idéntica, pero no sé si la opción estaba activa. Sigue como `[A MEDIR]`.
- **La app real contra tu servidor real:** eso es este paquete.

## Revisión y auditoría

Informe en `docs/quality/m23a-review-audit.md`, cuatro rondas. La última revisión y la última auditoría dan PASS sobre `c5fa4327` y
`d0ce046b`, que es lo que se entrega. Lo que queda abierto, con su motivo, está en `docs/improvements.md` §43.

## Lo que tienes que probar

| # | Haz esto | Debe pasar |
|---|---|---|
| 1 | Abre Home | **Ningún mix.** La tarjeta dice `Personalization warming up`. Si dice otra cosa, dímelo |
| 2 | Escucha una canción entera y dale a Me gusta a otra | Se comportan como siempre, y aparecen en Last.fm como hasta ahora |
| 3 | Settings → Privacy, apaga `Use my history for recommendations`. Cierra la app y ábrela | Sigue apagado |
| 4 | Con eso apagado, abre el mismo ajuste en el móvil y pide el informe | Apagado en el móvil. El informe dice `use_listening_history: false`. Déjalo **encendido** al terminar y vuelve a pedir el informe: `true` |
| 5 | Para el servidor, pulsa el interruptor y vuelve a arrancarlo (comandos abajo). Después sal de Privacy y entra | Tras pulsar, el interruptor **vuelve a donde estaba** con `Couldn't confirm that setting was saved. Check it again later.` Al volver a entrar, el aviso cambia a `Couldn't save that setting. It was put back.` y el valor es el de antes. Se apaga con la siguiente pulsación |
| 6 | Desvincula Last.fm con Home abierto en la otra app, y pide el informe | Home pasa a `Personalise your Home` **sin reiniciar**. El informe dice `link: not_linked` y ninguna señal |
| 7 | Vuelve a vincular la misma cuenta. Espera 10 minutos y pide el informe | Vuelve `Personalization warming up`, las señales reaparecen (21 artistas, 61 canciones) y el interruptor sigue como estaba |
| 8 | Pide la evaluación (comando abajo) | Cambia `evaluated` a la hora actual, sin que se muevan los `last_success` de `sync` |

Para el paso 5, desde `MeloraServer`. Primero parar:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml stop api
```

Y después de pulsar, arrancar:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml start api
```

Para el paso 8:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec api melora personalization evaluate --user joel
```

## Si algo falla

Dime el número del paso y qué ves. Con eso miro el registro y la base yo.

## Ejecutado por el orquestador en el emulador (2026-10-31)

A petición del owner, contra su servidor real, con la app de `c67db549`. Los 8 pasos dieron lo esperado, con estas diferencias:

- **Paso 4:** el «otro aparato» fue borrar los datos de la app y volver a entrar, la alternativa que admite A3.
- **Paso 6:** el desvincular lo hizo una llamada a la API desde otra sesión, con Home abierto en el emulador. La app de Windows no se usó.
- **Paso 7:** la autorización en Last.fm la dio el owner en su navegador. Las señales volvieron en unos 2 minutos, y Home cambió sin reiniciar.
- **Paso 2:** el Me gusta se deshizo después. Tras releer Last.fm siguen 61 amados y *Thunder Power* no está entre ellos.

**Sin ejecutar:** la app de Windows contra este servidor.
