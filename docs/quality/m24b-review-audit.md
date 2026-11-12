### M24b · Instancia y proveedores desde la app (2026-11-12)

**Origen:**
- Inventario: `docs/discovery/m24b-inventory.md`.
- Especificación: `docs/specifications/m24b-instance.md`.
- Maquetas: `docs/design/m24b-mobile.html` y `m24b-desktop.html`, aprobadas en D-360.
- ADR: `docs/decisions/0042-m24b-instance-and-providers.md`.
- Decisiones del owner: D-357 a D-360.
- Migración `0069_instance_read_grants`, que solo añade grants de lectura. `melora` queda en 0069.
- Versión de producto: **0.24.0**.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S1 | `ade655e3` | `GET /api/v1/server/stats`: versión, pistas y álbumes con audio, disco libre/total; cualquier sesión |
| S2a | `a7592987` | 0069: `GRANT SELECT (measured_at) ON lastfm_cache_usage` a `melora_app` |
| S2b | `26e21d3b` | `GET /api/v1/admin/status/lastfm-cache`: solo métricas (D-358) |
| R1 | `dfea5656` | `no-store` en las rutas nuevas y prueba de arquitectura de rutas protegidas |
| S3 | `5a925e6e` | `GET /api/v1/admin/providers`: freno, último fallo clasificado, puerta de Last.fm, vínculos en `auth_error` sin nombres |
| S3b | `83a65354` | `rate_limited_until` se devuelve tal cual (DM-6); el cliente dice «Retrying soon» |
| S4 | `34a4b697` | Test de YouTube Music y Spotify import (1 por proveedor cada 60 s, `server.maintenance.run`) |
| S5 | `c1f32c52` | Test de Last.fm que escribe en la puerta (10/26 paran, 29 abre, 13 por `record_signature_stop`) |
| R4 | `6f57dccb` | Spotify ya no da ok con el *pathfinder* roto (`EMBED_FALLBACK` → `provider_changed`), y restos |

**Integración:**
- I1 `09909fb6`: `/server/stats`.
- I2 `1389ecb3`: caché de Last.fm.
- I3 `af524c78`: `/admin/providers` con filas reales.
- I4 `135551a2`: Test contra `melora_ci`.

**Cliente:**

| Pieza | Commit | Qué es |
|---|---|---|
| C1 | `5129e22e` | tarjeta del servidor con cifras reales y la versión |
| C2 | `ca29d3d3` | Storage de admin: disco y caché de Last.fm |
| C5 | `f5daf783` | Server settings: nombre de solo lectura, retención con reautenticación, diario de seguridad |
| C6a/b/c | `fac82b32`, `8e13e906`, `66a39b21` | fuera calidad y descargas simultáneas; fuera código muerto; colores como tokens |
| C7 | `67940887` | entrada «Server» del escritorio con su hub y la miga (D-360) |
| R2a/b/c | `9aff8d34`, `9103d49c`, `5c435b9f` | la retención se refresca tras guardar; errores veraces; fidelidad a 06/07; una sola definición de las filas |
| R3a | `6ac24ace` | un 200 ilegible no dice «sin cambios»; la prueba de filas deja de ser vacía |
| C3 | `3e3ddeba` | pantalla Providers con datos reales y relectura cada 30 s mientras se ve |
| C4 | `7196f33f` | botón Test: resultado, cuenta atrás y desactivado con motivo (D-360) |
| R5a-e | `778a2255`, `1c3a87d2`, `c544f0ef`, `5a0b3b60`, `52ca4c57` | relectura fallida que no borra el Test, fidelidad, sello de sesión, 403 como «sin permiso» |
| R6 | `fa09e54e` | Providers relee al **abrir** aunque el hub tenga vivo el proveedor (encontrado en el banco) |

**Mutaciones vistas en rojo y revertidas**, una por pieza y dicha en cada commit. La última, de R6, condiciona la
invalidación a `false`, y la prueba nueva pasa a «Expected: 2, Actual: 1».

**Revisión y auditoría:**
- Todas las revisiones y auditorías de servidor y cliente dan PASS. Los hallazgos se cerraron en R1-R5.
- Las re-revisiones y re-auditorías de R5e y de R6 también dan PASS con observaciones.
- Una observación de la revisión de R6 es baja: la prueba ajustada no comprueba la ausencia de esqueleto durante la
  relectura de apertura. Va a mejoras §49.20.
- El resto de los no bloqueantes está en `docs/improvements.md` §49.1-20.

**Baterías:**
- Cliente: **4872 verdes** sobre el árbol final, con R6. Lo ejecutó el orquestador sobre `HEAD`, y `flutter analyze`
  sale sin incidencias.
  - El agente de R6 vio una vez en rojo `w1_list_rotation_from_store_test` (escritorio, álbum externo). Fue con su
    mutación puesta y no se repitió en ninguna de las dos ejecuciones completas posteriores. Queda vigilado como
    posible prueba frágil.
- Servidor, unitarias + arquitectura: 7641 verdes.
- Integración completa 1, tras la 0069: 2744 verdes y 1 omitida.
- Integración completa 2, sobre el árbol final del servidor: 2761 verdes, 1 omitida y 2 rojas (2 h 08 min).
  - Las dos rojas son de `test_lastfm_loved_item_store.py`, que viene de M22b. `NOW` se fija al importar, y la batería
    llegó a ese fichero más de una hora después de empezar.
  - Ese fichero, ejecutado solo, da 22 verdes. Anotado en §49.18.

**Rebuild:**
- Imágenes previas guardadas como `melora-api:pre-m24b` y `melora-worker:pre-m24b`.
- `melora` en `0069_instance_read_grants`.
- `/healthz` 200 y `/api/v1/server/stats` 401 sin sesión.
- `importlib.metadata.version("melora-server")` da `0.24.0` dentro del contenedor.
- Worker sin errores.
- El rol `melora_app` lee `lastfm_cache_usage` en `melora` (comprobado en transacción de solo lectura).

**Recorrido §5.2 en el banco.** Base `melora_ci`, api y worker temporales en el puerto 8001 y emulador Android con APK
recompilado. Se separa lo **visto en pantalla** de lo **medido**. Capturas en el scratchpad de la sesión
(`shots/m24b_*.png`).

1. **Oyente:**
   - Visto: la tarjeta dice «v0.24.0 · 5 tracks · 2 albums · 210 GB used of 1.1 TB», sin bloque de administración.
   - Medido: el `COUNT` en base da 5 pistas y 2 álbumes. Se sembraron 5 disponibles, 1 en cuarentena y 3 álbumes, uno
     de ellos solo con la de cuarentena. Su token recibe `403` en `/admin/providers`.
2. **Storage:**
   - Visto: «871 GB free of 1.1 TB», que coincide con `df -B1 /data/media` del contenedor salvo 12 KB entre dos
     medidas.
   - Visto: la caché muestra «Measured 5 min ago» y los topes de 50, 40, 20 y 5 MB, igual que el API.
   - Visto: tras `DELETE FROM lastfm_cache_usage`, «Not measured yet · The server measures it every hour.».
3. **Providers, todo bien:** visto YouTube Music y Spotify en «Working», Last.fm en «Configured» y «No problems
   recorded».
4. **Freno:**
   - Visto: «Slowed down · Downloads resume around 19:48», con el Test desactivado y «Can't test while slowed down».
   - **Defecto encontrado.** Al reabrir la pantalla no se pedía nada nuevo: 8 GET antes de abrir y 8 después. Se veía
     el freno ya levantado hasta el tic de 30 s.
   - Arreglado en R6 y vuelto a ver con APK nuevo. Al reabrir hay un GET (6 → 7), y el freno aparece y desaparece al
     momento.
5. **Requires update:** sembrados un job `available` hace 1 h y uno `failed/upstream_changed` ahora, y una importación
   `failed/provider_changed`.
   - Visto en las dos filas: «Requires update», «Last problem: … changed something · 22 s ago» y «Update the server to
     restore …».
6. **Last.fm suspendida:**
   - Visto: «Suspended», «Lifted only from the server console» y «Can't test while suspended».
   - Medido: `melora lastfm clear-stop` en el contenedor del banco la levanta, y la puerta queda vacía.
7. **Last.fm sin configurar:** api y worker del banco recreados con las dos variables vacías, mediante un override en
   el scratchpad.
   - Visto: «Not configured», la instrucción `Set MELORA_LASTFM_API_KEY and MELORA_LASTFM_SHARED_SECRET on the server and
     restart it`, y «Can't test until it's configured».
   - Visto: la caché dice «Last.fm isn't configured».
   - Después se restauraron las claves.
8. **Vínculo en `auth_error`:** visto «1 account needs to reconnect Last.fm». El nombre del vínculo sembrado no
   aparece.
9. **Test real:**
   - Visto: YouTube Music «Working · 863 ms», Spotify «Working · 501 ms» con la playlist `37i9dQZF1DXcBWIGoYBM5M`, y
     Last.fm «Working · 198 ms».
   - Visto: un segundo toque muestra «Test again in 0:38».
   - Medido: el API responde `429` con `retry_after_s: 41`, y el log estructurado tiene las tres líneas
     `admin.provider_test … result=ok`.
10. **Retención:**
    - Visto: «Change» pide la contraseña.
    - Visto: 90 días da «✕ Keep it for at least 180 days.» en el campo.
    - Visto: 365 se guarda y se ve en la fila y en el hub («Audit log kept 365 days»).
    - Visto: el registro de auditoría muestra la entrada. Sale como «scratch-admin · settings.audit_retention.changed»,
      la línea genérica de M24a; mejora §49.19.
11. **Calidad:** visto que Settings ya no tiene «Minimum quality», «Download quality» ni «Simultaneous downloads».

**Además, «sin permiso» a mitad de sesión:**
- Se bajó a `scratch-admin` a oyente con Providers abierta (`server.status.read` no se puede retirar suelto).
- Visto tras la relectura: «Administration · Restricted · You don't have permission to view this section», sin restos de
  la lista.
- Lo que **no** se vio: el `RestrictedState` *dentro* de Providers y «Your account can't run tests». Al cambiar el rol,
  la sesión pierde el permiso de administración entero y se restringe la pantalla completa antes que la tarjeta. El
  banco no tiene forma de quitar solo `server.status.read` o solo `server.maintenance.run`: el catálogo no deja
  retirarlos sueltos (`users.permission_not_revocable`). Esos dos estados quedan cubiertos solo por pruebas de widget
  (R5e).

**Instancia real, solo lectura:** como joel, la tarjeta muestra «v0.24.0 · 184 tracks · 12 albums», y Storage «871 GB
free of 1.1 TB». 12 álbumes con 184 pistas es correcto: 133 pistas no tienen fila en `album_track`, y solo cuentan los
álbumes con alguna pista con audio.

**No verificable en el banco** (cubierto solo por pruebas, como dice §5.2):
- disco no medible (`503` / `disk: null`);
- diario de seguridad en alarma;
- `timeout` del Test;
- «sin permiso» dentro de la tarjeta de Providers y en el Test (ver arriba).

**Escritorio: solo pruebas de widget.** El recorrido fue en el emulador Android. La entrada «Server» de la barra
lateral, su hub y la miga (D-360), y las pantallas D04-D07, no se han visto con la aplicación de Windows en marcha en
este milestone. Las desviaciones de escritorio de abajo salen de las revisiones de código contra la maqueta, no de verlo
en pantalla.

**Desviaciones conocidas respecto a las maquetas (no bloqueantes):**
- Escritorio, Providers (D04):
  - la línea «Update the server…» se muestra también donde D04e/f no la pintan;
  - los textos de «Last problem» son los móviles y no los de D04;
  - el icono de proveedor es de 36 px;
  - el relleno difiere ligeramente.
- Móvil, Providers: el acento de la fila va por resultado (maqueta 05). En escritorio es el azul de `.row.live`.
- Escritorio, Settings: el grupo de administración repite Storage, Providers y Server settings, que también están en el
  hub «Server» de la barra lateral (C7).
- Escritorio, D06/D07: títulos de grupo y textos del diálogo distintos de la maqueta (§49.5-6).
- «Streaming quality» sigue en Settings: no estaba en D-358.5 ni en D-359.2, y lo decide el owner (§49.9).

**Limpieza:**
- La app del emulador vuelve a 8000 como joel.
- Banco desmontado: contenedores y volúmenes borrados, `bench_off.sql` aplicado y los assets sembrados borrados de
  `melora_ci`. La retención de auditoría de `melora_ci`, que el criterio 10 dejó en 365, vuelve a 730.
- Contraseñas y tokens de prueba borrados.
- Emulador apagado.
- No quedan procesos de la sesión vivos.
