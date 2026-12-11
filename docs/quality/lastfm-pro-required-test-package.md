# Aviso «Last.fm requiere Pro» · Registro de prueba

Decisión: D-459. Plan: `docs/plans/lastfm-pro-required-notice.md`. Estado que se entrega: `main` local tras `0d61afc8`
(sin subir). Servidor de desarrollo reconstruido (api + worker) y base `melora` migrada a `0088_lastfm_pro_required`.

## Qué es

Desde ~2026-12-01 Last.fm responde **error 33 «Pro Required»** a toda lectura con una clave cuyo dueño no tenga Pro.
Antes Melora lo trataba como un fallo de lectura más, reintentaba en silencio y **perdía los likes** que enviaba
(los borraba de la cola). Ahora:

- El servidor **detecta** el 33, lo marca en el estado de la instancia y **deja de leer**; vuelve a comprobarlo
  cada ~6 h con una única llamada, y en cuanto la clave tenga Pro se reanuda solo.
- **Scrobbling y «now playing» siguen** funcionando (no necesitan Pro).
- **Los likes no se pierden**: se quedan en la cola y se envían cuando vuelva Pro. Al recuperar Pro, o al vincular
  una cuenta, se reconcilian todos los likes de Melora con Last.fm (también los dados antes de vincular).
- Administración → Proveedores muestra el chip **«Pro required»** y un banner ámbar; **Test** lo comprueba en vivo.
- Perfil → **Recommendations** («Services that learn from what you play») lista los proveedores; cada uno abre su
  pantalla. La de Last.fm explica la pausa.

## Lo que ya he medido yo

| qué | resultado |
|---|---|
| Unidad + arquitectura del servidor | 10150 verdes; las 2 rojas de arquitectura que causó la serie, arregladas (arquitectura 472) |
| Integración completa, sola | 3437 verdes; 3 rojas de contrato (campo nuevo, migración nueva) arregladas y re-medidas (15 verdes) |
| Cliente completo | 5722 verdes sobre el árbol final (tras `0d61afc8`); `analyze` limpio |
| Revisión y auditoría | PASS tras arreglos; re-revisión y re-auditoría de `eb3c309a..0d61afc8`: las dos PASS |

**Medido en vivo contra el Last.fm real** (registros del worker y base `melora`, tras reconstruir):

- La reconciliación encoló 3 likes; el worker intentó `track.love`, recibió el 33, **devolvió el like a la cola**
  (`fate=requeue`) y marcó la instancia (`lastfm.pro_required.detected`).
- Base: `pro_required_since` puesto, próxima comprobación a ~6 h, los 3 likes `pending` con 0 intentos.

**Visto en pantalla en el emulador Android** (cuenta `joel`, servidor `10.0.2.2:8000`):

1. Perfil → Administración: «Providers · 1 needs attention».
2. Proveedores: Last.fm con chip **«Pro required»**, «Needs Last.fm Pro» y el banner ámbar explicativo.
3. **Test** en Last.fm: «Failed: Last.fm needs Last.fm Pro», «Last checked just now».
4. Perfil: entrada **«Recommendations · Services that learn from what you play»**.
5. Recommendations: «Last.fm · Paused: Pro required».
6. Last.fm: aviso «recommendations and loved sync are paused… your likes will be sent when it's back»; «Paused ·
   Last.fm requires Pro on this server».
   - **Defecto encontrado aquí y arreglado (`0d61afc8`)**: las ventajas «Recommendations on Home» y «Your loved
     tracks in sync» seguían con check verde y se ofrecía «Sync now». Ahora salen atenuadas, sin «Sync now», y
     «Automatic scrobbling» sigue en verde. Re-visto en el emulador tras el arreglo.

**No visto en pantalla**, con motivo:

- La tarjeta «Recommendations paused» de Inicio: tu Inicio conserva los mixes antiguos, y la tarjeta sólo sale
  cuando no hay ninguno (decisión del plan). Cubierto por pruebas de widget.
- La vuelta de Pro: no se puede provocar sin pagar Pro. Cubierto por pruebas de integración (limpia la marca,
  reanuda lecturas y reconcilia likes).
- **Escritorio (Windows): sin ver.** Compila (`flutter build windows`), pero la herramienta de control de escritorio
  sólo me deja manejar la Melora instalada, no el ejecutable recién compilado. Pendiente de ver: Ajustes →
  Recommendations → Last.fm, el banner de Proveedores y la tarjeta de Inicio, que tienen pruebas de widget en las dos
  shells.

## Otros dos arreglos que van en la misma subida

- `d285272e` — **la foto de perfil** en el avatar de Inicio y en la barra de título del escritorio (lo reportaste tú).
  Pruebas verdes; en el emulador el avatar se ve, pero la cuenta `joel` no tiene foto, así que la foto no la he visto.
- `8a6504f0` — **iconos de la barra lateral de Administración** en escritorio (lo reportaste tú). Pruebas verdes;
  **no vistos renderizados** (sólo escritorio, ver arriba).

## Anotado, sin cambio (decisión mía, revisable)

- Un ciclo desvincular/vincular reenvía todos los likes con la clave de la instancia (cupo compartido). Posible
  arreglo futuro: intervalo mínimo entre vínculos.
- Sin evento en tiempo real para el aviso: aparece al refrescar la pantalla.
- La prueba de arquitectura que limita el cerrojo sin tasa a la sonda de Pro dejaría pasar una función anidada
  dentro de la sonda (bajo, sin ningún caso hoy). Endurecimiento opcional de la prueba.
- El icono de la entrada «Recommendations» del perfil sigue siendo el de Last.fm; cuando llegue ListenBrainz
  conviene uno genérico.

## Lo que la reconstrucción hizo en tu stack de desarrollo

- Aplicó la migración `0088` a la base `melora`.
- El worker intentó un `track.love` real en tu cuenta de Last.fm (`joel_97`): lo rechazó con el 33, así que **no se
  envió nada**; el like quedó en cola.

## Tu parte

Lo que más importa y yo no he podido ver: **el escritorio de Windows** (Ajustes → Recommendations → Last.fm,
Administración → Providers, iconos de la barra lateral de Administración). Y si quieres, lo mismo en el móvil, con
api y worker ya reconstruidos en tu stack de desarrollo.

## Si todo va bien

Dime **APROBADO** y, con tu permiso, subo la serie a GitHub (`main`). El siguiente milestone sería ListenBrainz.
