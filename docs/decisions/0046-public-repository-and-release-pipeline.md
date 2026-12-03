# ADR-0046: Repositorio público y publicación con GitHub Actions

- Status: **Accepted (2026-12-03)**. Decisiones del owner que lo enmarcan: **D-423** (licencia GPL-3.0-or-later),
  **D-424** (publicar el repositorio entero, con el historial reescrito) y **D-425** (qué se publica en cada release).
- Date: 2026-12-03
- Sustituye: nada. Hasta hoy Melora sólo se construía en el equipo del owner (ADR-0010 para las imágenes).
- Marcas: **[DECISIÓN]** es firme; **[RIESGO]** es un coste aceptado con su disparador de revisión.

## Context

El owner da Melora por estable (M30 APROBADO, D-422) y quiere usarla:

- el **servidor** en su ZimaOS, a partir de imágenes ya construidas;
- los **clientes** instalados desde una página de descargas.

Hasta ahora todo se construía a mano en este equipo: las imágenes con `docker compose build`, el APK con la clave de
depuración y el ejecutable de Windows con un arreglo local de `VCToolsVersion`. No había repositorio remoto, licencia
ni versión común: el cliente decía `0.1.0+1` y el servidor `0.24.0`.

## Decision

1. **[DECISIÓN] Un único repositorio público: `github.com/twindragon97/Melora`.** Contiene cliente, servidor, `docs/`
   y la configuración de los agentes (D-424). Se sube **sólo `main`**, nunca las ramas locales de worktrees.

2. **[DECISIÓN] El historial se reescribe una vez, antes de la primera subida**, y no se vuelve a reescribir:
   - el autor y el *committer* de todos los commits pasan a la dirección que el owner nombró para su cuenta;
   - un ejemplo de contraseña débil que coincidía con una credencial antigua suya se sustituye por otro de la misma
     forma.

   Los hashes cambian. Los que citan los documentos se resuelven con `docs/history/hash-map.txt`, que se genera en la
   misma reescritura. La copia del historial anterior queda **fuera** del repositorio, en el equipo del owner.

3. **[DECISIÓN] La versión sale de la etiqueta.** Un *tag* `vX.Y.Z` dispara la publicación:
   - el cliente se construye con `--build-name X.Y.Z` y un `--build-number` que **sube siempre**: el número de
     ejecución del *workflow*. Si no subiera, Android rechazaría instalar el APK encima del anterior;
   - las imágenes se etiquetan `X.Y.Z` y `latest`.

   El primer release es **pre-release** hasta que el owner lo haya instalado.

4. **[DECISIÓN] Imágenes: dos, desde el mismo Dockerfile**, como fija ADR-0010:
   - `ghcr.io/twindragon97/melora-api`, que sirve HTTP y no lleva descargador;
   - `ghcr.io/twindragon97/melora-worker`.

   Sólo **linux/amd64**. Se publica además un compose de despliegue con `image:` en vez de `build:`. Es un fichero
   **aparte** del compose de desarrollo, que sigue igual y lo vigilan sus pruebas de arquitectura.

5. **[DECISIÓN] Clientes, en cada release:**
   - **Android:** APK firmado con una clave propia de release. Gradle la lee de variables de entorno y, si no están,
     firma con la de depuración, así los builds locales siguen funcionando. La clave y sus contraseñas viven en los
     secretos del repositorio y en una copia del owner **fuera** del repositorio.
   - **Windows:** instalador `.exe` hecho con Inno Setup, con icono, acceso directo y desinstalador.
   - **Linux:** `.AppImage`. La plataforma Linux se añade al cliente **sólo para que compile y se empaquete**. No se
     ha probado en ningún aparato. Que suene o guarde la sesión depende de que sus *plugins* soporten Linux, y eso
     queda para cuando el owner lo pruebe.

6. **[DECISIÓN] Un solo icono para todo:** `branding/melora-logo.png`, copia del diseño del owner
   (`Melora UI-UX Design/assets/melora-logo.png`). Va en una ruta sin espacios porque el owner pegará su URL *raw* en
   ZimaOS. De él salen los iconos de Android, de Windows (`.ico`) y del AppImage.

7. **[DECISIÓN] Seguridad de los *workflows*:**
   - se disparan por *tag* o a mano, nunca por `pull_request`, así que los secretos no quedan al alcance de código
     ajeno;
   - `permissions:` mínimos por *job*: `packages: write` sólo para las imágenes y `contents: write` sólo para crear el
     release;
   - las versiones de Flutter (3.41.7) y de las *actions* van fijadas.

8. **[DECISIÓN] Licencia GPL-3.0-or-later** (ADR-0013, D-423), con el texto en `LICENSE`.

## Consequences

- **[RIESGO] Perder la clave de firma de Android impide publicar actualizaciones que se instalen encima.** La copia
  del owner es la única recuperación. Disparador: si la clave se pierde o se filtra, hay que generar otra, y cada
  usuario tendrá que desinstalar la app una vez.
- **[RIESGO] La app que el owner tiene hoy instalada está firmada con la clave de depuración.** El primer APK de
  release no se instala encima: hay que desinstalar una vez, y con ello se pierde la sesión guardada.
- **[RIESGO] Las pruebas no corren en CI.** Las de integración necesitan PostgreSQL con varias bases y roles, y los
  *workflows* de este ADR sólo construyen y publican. La batería sigue siendo la puerta, en este equipo y antes de
  cada *tag*. Disparador: cuando haya contribuciones externas, añadir un *workflow* de pruebas sin secretos.
- **[RIESGO] Linux se publica sin probar.** Se dice así en el README y en las notas del release.
- **Los hashes citados en `docs/` y en la memoria anteriores al 2026-12-03 ya no existen en el repositorio público.**
  Se traducen con `docs/history/hash-map.txt`.
