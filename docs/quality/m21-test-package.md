# M21 · Paquete de prueba: vincular Last.fm

Especificación `docs/specifications/m21-lastfm-link.md` (D-287..D-289, ADR-0033). Servidor reconstruido (api y worker
juntos, migración 0044 aplicada) y app de escritorio lanzada desde `main`. En el móvil hace falta la app nueva
(`flutter run`): la instalada todavía tiene el panel de ejemplo de Last.fm.

## Qué cambia para ti

- **Perfil → Last.fm** (y Ajustes en escritorio) tiene una tarjeta de verdad:
  - «Connect» abre el **navegador del sistema** en Last.fm; la tarjeta se queda esperando con «I've authorized»,
    «Open again» y «Cancel»;
  - al autorizar, Last.fm te devuelve a una página neutra de Melora y la app pasa **sola** a «Connected as
    <tu usuario>»; Home, Perfil y Ajustes cambian sin reiniciar;
  - «Disconnect» pide confirmación y, después, te ofrece abrir la página de Last.fm donde se revocan las apps.
- Tu acceso a Last.fm se guarda **cifrado** en el servidor y es sólo tuyo; ningún otro usuario lo ve.
- **Una cuenta de Last.fm por servidor:** si otro usuario de Melora intenta vincular la misma, se le avisa sin decirle
  quién la tiene.
- Todavía **no** hay scrobbling ni recomendaciones (M22 y M23): las ventajas salen como «Coming soon».

**Límites conocidos:** si Last.fm va muy lento al confirmar (más de ~12 s), puede tocar empezar la vinculación otra
vez; el enlace a medias caduca a los 60 min.

## Paso previo (una vez)

1. Con tu cuenta de Last.fm, crea la aplicación en <https://www.last.fm/api/account/create>: nombre «Melora»; el campo
   *Callback URL* puede quedar vacío (Melora lo manda en cada petición). Apunta la **API key** y el **Shared secret**.
2. Averigua la IP de tu PC en la red de casa (la necesita el navegador del móvil para volver a Melora):
   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -eq 'Dhcp' } | Select-Object IPAddress, InterfaceAlias
   ```
3. Comprueba que el fichero de entorno no tiene ya esas variables (sólo muestra los nombres):
   ```powershell
   Select-String -Path "C:\Users\Joel\Documents\Melora\MeloraServer\.env" -Pattern '^MELORA_(LASTFM_|PUBLIC_URL)' | ForEach-Object { ($_.Line -split '=')[0] }
   ```
   Si sale alguna, bórrala del fichero antes de seguir.
4. Añádelas sin que el secreto quede en el historial de la consola (cambia `<tu api key>` y `<IP>`):
   ```powershell
   $envFile = "C:\Users\Joel\Documents\Melora\MeloraServer\.env"
   $secret = Read-Host "Last.fm shared secret" -AsSecureString
   $plain = [System.Net.NetworkCredential]::new("", $secret).Password
   Add-Content $envFile "MELORA_LASTFM_API_KEY=<tu api key>"
   Add-Content $envFile "MELORA_LASTFM_SHARED_SECRET=$plain"
   Add-Content $envFile "MELORA_PUBLIC_URL=http://<IP>:8000"
   Remove-Variable plain, secret
   ```
5. Avísame y recreo api y worker para que lean las variables (o hazlo tú desde `MeloraServer`):
   ```powershell
   docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d api worker
   ```

## Medido por mí

- **Servidor:** pruebas unitarias y de arquitectura en verde; batería de integración completa en verde, incluidas las
  cuatro de M21 (cifrado, rutas y carreras, *callback* y sondeo con el rol del worker) contra Postgres real.
- **App:** pruebas y análisis limpio.
- **Revisión y auditoría:** cinco rondas de revisión y cinco de auditoría de seguridad, todas en PASS al cierre; todo
  lo arreglado después se volvió a revisar. Informe `docs/quality/m21-review-audit.md`; restos en `improvements.md`
  §36.

## Escenarios (móvil y escritorio)

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | Antes del paso previo, abre Perfil → Last.fm | «Not configured», «Connect» desactivado; tú (Owner) ves qué variables faltan; un usuario normal no |
| **E2** | Tras el paso previo, pulsa «Connect» | Se abre el navegador en Last.fm; la tarjeta espera con «I've authorized», «Open again», «Cancel» |
| **E3** | Pulsa «I've authorized» **sin** haber autorizado | «Not authorized yet» y sigue esperando |
| **E4** | Autoriza en Last.fm y **vuelve a la app** sin pulsar nada (D-290) | El navegador se queda en Last.fm (Last.fm no redirige en este flujo); al volver, la tarjeta muestra «Checking…» un instante y pasa **sola** a «Connected as <tu usuario>»; si te quedas mirando la app sin cambiar de ventana, en ≤ 10 s. Home, Perfil y Ajustes cambian sin reiniciar |
| **E5** | Desconecta, vuelve a «Connect» y prueba «Open again» y luego «Cancel» | «Open again» abre la misma página; «Cancel» vuelve a «Connect» |
| **E6** | (Opcional) Con otro usuario de Melora, vincula **tu misma** cuenta de Last.fm | Aviso de que ya está vinculada a otro usuario del servidor, sin decir cuál |
| **E7** | «Disconnect» | Confirmación; después, enlace a gestionar apps en Last.fm («Manage apps» cierra la hoja y abre el navegador) |
| **E8** | Mira el resto de la pantalla | Ventajas en «Coming soon»; «Powered by Last.fm» abre last.fm |
| **E9** | (Opcional) Con «reducir movimiento» del sistema | Sin animaciones; el lector de pantalla anuncia la espera y el resultado |

## Qué necesito de ti

- Para E1–E9: **bien**, o qué viste (pantalla y plataforma).
- Si todo va bien, tu **APROBADO** de M21.
