<p align="center">
  <img src="branding/melora-logo.png" alt="Melora" width="160">
</p>

<h1 align="center">Melora</h1>

<p align="center">
  Tu propio servicio de música, en tu servidor y para varias personas.
</p>

---

Melora es una plataforma de música **autohospedada y multiusuario**, con una experiencia parecida a la de Spotify.
Buscas una canción, el servidor la descarga una sola vez y la comparte entre todas las cuentas. Cada persona tiene
sus propios favoritos, playlists, historial y recomendaciones, y nadie ve los de los demás.

Tiene dos partes:

- **MeloraServer**: el servidor (Python, FastAPI, PostgreSQL), que se instala con Docker.
- **MeloraClient**: la app (Flutter), con una interfaz para el móvil y otra distinta para el escritorio.

## Qué hace

**Escuchar**
- Búsqueda en YouTube Music. Lo que no está en tu servidor se pide con un toque, y el servidor elige la mejor versión
  o te pregunta cuando duda.
- Reproductor con cola al estilo de Spotify: la cola manual tiene prioridad sobre la de la lista. Reproducción sin
  pausas y sesión privada.
- Biblioteca: favoritos, playlists, álbumes y artistas guardados, e historial.
- Importar playlists de Spotify pegando su enlace.

**Last.fm**
- Conectar tu cuenta y hacer *scrobbling* automático.
- Tus «Loved» de Last.fm se sincronizan con tus favoritos.
- Mixes y recomendaciones en Inicio a partir de lo que escuchas.

**Administrar tu servidor** (cuentas Owner y Admin)
- Usuarios e invitaciones, con roles.
- Cola de descargas del servidor: pausa general, trabajos en paralelo, prioridad y reintentos.
- Almacenamiento, proveedores y fusión de duplicados del catálogo.
- Ajustes del servidor y registro de auditoría.
- Copias de seguridad y restauración.

**Y además**
- Las descargas se deduplican: una canción se guarda una vez aunque la pidan diez personas.
- Tema oscuro, claro o automático.
- Inglés y español.
- Cambios en tiempo real entre tus dispositivos.

## Instalar

Todo se publica en la [página de releases](https://github.com/twindragon97/Melora/releases).

### El servidor (Docker, ZimaOS)

Las imágenes están en el registro de GitHub, sólo para `linux/amd64`:

```
ghcr.io/twindragon97/melora-api
ghcr.io/twindragon97/melora-worker
```

Los pasos completos están en [`MeloraServer/deploy/README.md`](MeloraServer/deploy/README.md): el compose de
despliegue, las variables y la primera puesta en marcha. En ZimaOS se importa ese compose como app personalizada.
El icono es [`branding/melora-logo.png`](branding/melora-logo.png).

### La app

| plataforma | fichero del release | estado |
|---|---|---|
| Android | `Melora-<versión>.apk` | en uso a diario |
| Windows | `Melora-<versión>-setup.exe` | en uso a diario |
| Linux | `Melora-<versión>-x86_64.AppImage` | **se construye, pero nadie la ha probado todavía** |

Al abrir la app por primera vez, escribe la dirección de tu servidor y entra con tu cuenta.

> **Android, sólo si tenías instalada una versión anterior a la primera publicada aquí:** estaba firmada con otra
> clave, así que hay que desinstalarla una vez antes de instalar el APK nuevo. Desde entonces, las actualizaciones se
> instalan encima.

## Desarrollo

- Cliente: Flutter 3.41.7. Desde `MeloraClient/`: `flutter pub get`, `flutter test`, `flutter run`.
- Servidor: Python 3.12 con `uv`. Ver [`MeloraServer/README.md`](MeloraServer/README.md).
- Las decisiones de arquitectura están en [`docs/decisions/`](docs/decisions/) y las de producto en
  [`docs/discovery/open-questions.md`](docs/discovery/open-questions.md).
- Las releases se publican con GitHub Actions al subir una etiqueta `vX.Y.Z` (ADR-0046).

Melora se ha construido con ayuda de agentes de Claude Code. Su configuración está en `.claude/`, y las reglas que
siguen están en `.claude/rules/`.

## Licencia

[GPL-3.0-or-later](LICENSE). Melora descarga música de servicios de terceros. **Respetar sus condiciones y los
derechos de autor de lo que descargas es responsabilidad de quien instala y usa su servidor.**
