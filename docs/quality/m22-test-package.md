# M22 · Paquete de prueba: scrobbling a Last.fm

Especificación `docs/specifications/m22-scrobbling.md` (D-292 a D-298, ADR-0034). El servidor ya está reconstruido, con la
migración 0045 aplicada a tu base. **Todo lo que escuches a partir de ahora se envía de verdad a tu perfil de Last.fm, y no se
puede borrar desde Melora.**

## Antes de empezar

Cierra la app de escritorio que tengas abierta: es de una compilación anterior. Después, desde `MeloraClient`:

```bash
$env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

En el móvil hace falta la app nueva (`flutter run`). La instalada sigue funcionando, pero no envía «Now Playing» ni ve la
línea de estado.

## Qué cambia para ti

- **Automatic scrobbling** en verde en la tarjeta, y el subtítulo `Melora sends every play to your profile.`
- Cada escucha que cuenta llega a tu perfil, con la hora en que empezó. Si no hay conexión, llega al volver.
- Tu perfil muestra «escuchando ahora» al empezar una pista. Nunca en sesión privada.
- Tus Me gusta nuevos ponen corazón en Last.fm; quitarlos lo retira. Un Me gusta **anterior a vincular** no se toca.
- **Recently scrobbled** en la pantalla de Last.fm, con tus 3 últimas.
- **Cambiar de servidor olvida la sesión** (D-297): volver a ese servidor pide contraseña.

## Medido por mí

- **Servidor:** batería de integración 1801 pasadas y 1 omitida; unitarias y arquitectura 4775. Las de M22 corren contra
  PostgreSQL real y un Last.fm simulado con las respuestas que mediste.
- **App:** 3312 pruebas y análisis limpio.
- **Humo sobre tu servidor:** vínculo `linked` con recuentos a 0, recientes vacío, `401` y `422` en Now Playing; sin enviar
  nada a Last.fm. Entré con tu cuenta de desarrollo: en tu lista de sesiones puede constar «Humo M22», ya cerrada. Fui yo.
- **Sin probar de extremo a extremo:** app real, servidor real y Last.fm real juntos. Eso es este paquete.

## Revisión y auditoría

Informe en `docs/quality/m22-review-audit.md`. Servidor y app: la última revisión y la última auditoría dan PASS, también en el
cambio de sesión, que pasó ocho rondas. Lo que queda abierto de sesión está en `docs/improvements.md` §39, en el milestone
«Sesión: endurecimiento» de D-298. **Un hueco de `resume` queda fuera por exigir diseño propio:** se alcanzaría cambiando de
servidor durante la pantalla de arranque, y esa pantalla no tiene controles.

## Escenarios

En móvil y escritorio, salvo donde se diga.

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Reproduce una pista más de 30 s y la mitad | Sale en tu perfil con su hora de inicio y en «Recently scrobbled», sin reiniciar |
| **E2** (M13) | Haz lo mismo con varias pistas reales, alguna con «Remastered» o similar | Título y artista como en Melora, y Last.fm los reconoce. **Dime si alguno sale mal:** con esto se revisan D-293.15 y D-294.2 |
| **E3** | Salta una pista antes de tiempo; luego repite entera una que cuente | La saltada no sale; la repetida sale dos veces |
| **E4** | Activa la sesión privada y escucha | Ni «escuchando ahora» ni scrobble. Si la activas con el aviso ya enviado, el aviso no se retira |
| **E5** | Empieza una pista, pausa y reanuda; luego salta rápido | «Escuchando ahora» al empezar; pausar no reenvía. Con saltos de menos de 2 s, el perfil puede quedarse con la anterior hasta la siguiente |
| **E6** | Escucha sin red y vuelve a conectarte | Llegan en orden. Una escucha anterior a vincular no llega |
| **E7** | Da Me gusta a una pista nueva y quítalo. Quita uno anterior a vincular. Da uno en sesión privada | Corazón y se va. El anterior no cambia nada en Last.fm. En sesión privada también se envía |
| **E8** | Fuerza la línea de estado (abajo) | `1 scrobble unconfirmed · Retry` y `1 discarded`, sin botón de cerrar. `Retry` abre el aviso de duplicados; `Retry anyway` pasa a `Retrying…`, y la línea baja |
| **E9** | Con la línea aún visible, pulsa «Disconnect» | Pasa a `Checking…` y la hoja dice cuántas se descartan. Sin pendientes, sólo el texto de siempre |
| **E10** | Revincula con la misma cuenta; si tienes otra, también con ésa | La misma entrega lo pendiente. La otra no, y «Recently scrobbled» se vacía. Tu historial de Melora no cambia |
| **E11** | Perfil → «Change server», sale y vuelve al mismo servidor; cierra y abre la app | Aviso inmediato, y en 2 s como mucho pantalla de conexión. Pide contraseña, también tras reabrir |
| **E12** | (Opcional) Reducir movimiento y lector de pantalla | Sin animaciones, se anuncia, y `Retry` se activa desde el lector |
| **E13** (M14) | **El último.** Revoca Melora en <https://www.last.fm/settings/applications>, reproduce más de 30 s, y luego `Reconnect` | No es instantáneo: se detecta cuando el worker intenta enviar, unos segundos después de que la escucha cuente. **Dime qué ves.** Debería salir `Last.fm access was revoked or expired`, y al reconectar se entrega lo pendiente. Es una inferencia sin medir: yo busco el código en los registros del worker, y si no es 9, el ADR dice qué cambia |

### Forzar la línea de estado (E8)

Crea una escucha sin confirmar y una descartada en tu cuenta. **Si pulsas `Retry anyway`, «Melora Prueba – Prueba de
reintento» se queda en tu perfil para siempre.** Desde `MeloraServer`, una orden y luego la otra:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml cp tools/m22_forzar_estado.sql postgres:/tmp/m22.sql
```

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d melora -v usuario=joel -f /tmp/m22.sql'
```

La app se actualiza al volver a primer plano.

## Desviaciones del prototipo (spec §9.8)

1. La línea de estado no existe en el HTML.
2. Dos ventajas con `Coming soon` y una en verde; el prototipo enciende las tres.
3. El aviso de reintento y la frase de la hoja de desvincular no existen en el HTML.
4. «Recently scrobbled» se oculta sin datos; el prototipo siempre tiene 3 de ejemplo.
5. `Melora sends every play…` no es literal: las saltadas y las privadas no se envían.

## Límites que ya conoces

- La primera canción justo al abrir la app puede no salir como «escuchando ahora», mientras se carga el estado del vínculo. El
  scrobble sale igual.
- Si el borrado del almacén seguro falla al cambiar de servidor, la sesión guardada podría seguir ahí sin aviso (§39, F4).

## Qué necesito de ti

Para E1 a E13: **bien**, o qué viste, con pantalla y plataforma. Si todo va bien, tu **APROBADO** de M22.
