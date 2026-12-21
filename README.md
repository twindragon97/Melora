<p align="center">
  <img src="branding/melora-logo.png" alt="Melora" width="160">
</p>

<h1 align="center">Melora</h1>

<p align="center">
  Tu propio servicio de música, en tu servidor y para varias personas.
</p>

<p align="center">
  <a href="https://github.com/twindragon97/Melora/releases">Releases</a> ·
  <a href="MeloraServer/deploy/README.md">Guía de instalación</a> ·
  <a href="MeloraServer/deploy/PARAMETERS.md">Parámetros del servidor</a> ·
  <a href="LICENSE">GPL-3.0-or-later</a>
</p>

---

Melora es una plataforma de música **autohospedada y multiusuario**, con una experiencia parecida a la de Spotify.
Buscas una canción y el servidor la descarga una sola vez para compartirla entre todas las cuentas. Cada persona
tiene sus propios favoritos, playlists, historial y recomendaciones, y nadie ve los de los demás.

## Contenido

- [Qué hace](#qué-hace)
- [Cómo está hecho](#cómo-está-hecho)
- [Instalar el servidor](#instalar-el-servidor)
- [Instalar la app](#instalar-la-app)
- [Servicios externos opcionales](#servicios-externos-opcionales)
- [Datos de terceros, atribución y privacidad](#datos-de-terceros-atribución-y-privacidad)
- [Para quien publica Melora](#para-quien-publica-melora)
- [Desarrollo](#desarrollo)
- [Licencia](#licencia)

## Qué hace

**Escuchar**
- Búsqueda en YouTube Music. Lo que no está en tu servidor se pide con un toque, y el servidor elige la mejor versión.
  Si duda entre varias, te pregunta.
- Reproductor con cola al estilo de Spotify: la cola manual tiene prioridad sobre la de la lista.
- Reproducción sin pausas entre canciones y sesión privada.
- Controles del sistema en Android y en Windows: notificación, pantalla de bloqueo y teclas multimedia.
- Biblioteca con favoritos, playlists, álbumes y artistas guardados, e historial.
- Importación de playlists de Spotify pegando su enlace.

**Recomendaciones para todas las cuentas**
- Mixes en Inicio: Daily Mix, Discovery, Deep Cuts, mixes de artista y de género, y radios a partir de una canción,
  un álbum o un artista. Cada familia se renueva a su ritmo: los Daily cada día, Discovery cada semana, etc.
- Se generan con tu historial de escuchas en Melora y con el grafo musical de **ListenBrainz y MusicBrainz**. No hace
  falta vincular ninguna cuenta externa.
- Puedes dejar de usar tu historial para las recomendaciones desde Perfil.

**Last.fm (opcional)**
- Vincular tu cuenta y hacer *scrobbling* automático.
- Sincronizar tus «Loved» con tus favoritos.
- Si la clave de la instancia tiene Last.fm Pro, Last.fm aporta también a los mixes, junto a ListenBrainz.
- Sin Pro, la sincronización de «Loved» y las recomendaciones de Last.fm quedan en pausa. El *scrobbling* sigue
  funcionando, y la app lo avisa (ver [Last.fm](#lastfm)).

**Administrar tu servidor** (cuentas Owner y Admin)
- Usuarios e invitaciones, con roles Owner, Admin y Oyente.
- Cola de descargas del servidor: pausa general, trabajos en paralelo, prioridad y reintentos.
- Almacenamiento, estado de los proveedores y fusión de duplicados del catálogo.
- Ajustes del servidor y registro de auditoría.
- Copias de seguridad y restauración.

**Y además**
- Las descargas se deduplican: una canción se guarda una vez aunque la pidan diez personas.
- Cambios en tiempo real entre tus dispositivos.
- Tema oscuro, claro o automático.
- Inglés y español.

## Cómo está hecho

| parte | qué es | tecnología |
|---|---|---|
| **MeloraServer** | API, worker de descargas y recomendaciones, base de datos | Python 3.12, FastAPI, PostgreSQL, Docker |
| **MeloraClient** | La app, con una interfaz para el móvil y otra distinta para el escritorio | Flutter (un solo código) |

- El **catálogo** (pistas, álbumes, artistas y los ficheros de audio) es **compartido** y se deduplica.
- Todo lo **personal** va separado por cuenta y no se comparte nunca: favoritos, playlists, historial, mixes,
  credenciales de Last.fm y preferencias.
- Las sesiones usan tokens de acceso de vida corta, con rotación y revocación de los tokens de refresco.
- Las contraseñas, los tokens y los secretos de terceros nunca se guardan en claro.

## Instalar el servidor

Todo se publica en la [página de releases](https://github.com/twindragon97/Melora/releases). Las imágenes están en el
registro de GitHub, sólo para `linux/amd64`:

```
ghcr.io/twindragon97/melora-api
ghcr.io/twindragon97/melora-worker
ghcr.io/twindragon97/melora-postgres
```

El servidor se instala con el [`docker-compose.yml`](docker-compose.yml) de la raíz de este repositorio. Todos sus
valores son literales y **no hay `.env`**: se edita el propio fichero, o el formulario de la app en ZimaOS. Como
mínimo hay que poner el primer Owner en el servicio `api`, con `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y
`MELORA_OWNER_PASSWORD`.

- **ZimaOS:** en la tienda de apps, **Instalar una app personalizada → Importar**, con ese compose tal cual. Las
  pistas y las copias quedan en `/DATA/AppData/melora/media` y `/DATA/AppData/melora/backups`.
- **Docker en la línea de órdenes:** descarga el compose, edita el Owner y arranca. Para una versión concreta, usa el
  enlace fijo a su etiqueta y no `main`. La de este ejemplo es la `1.0.0-rc.4`:

  ```sh
  curl -fLO https://raw.githubusercontent.com/twindragon97/Melora/v1.0.0-rc.4/docker-compose.yml
  docker compose up -d
  ```

- **Restaurar una copia:** el servicio `restore` está en `docker-compose.restore.yml`. Se lanza fusionado con el
  compose principal y con el nombre del proyecto:
  `docker compose -p melora -f docker-compose.yml -f docker-compose.restore.yml run --rm restore /backups/<copia> --yes`.
  Sin `--yes` sólo muestra lo que restauraría.

La guía de instalación, [`MeloraServer/deploy/README.md`](MeloraServer/deploy/README.md), cubre:
- los pasos completos;
- la red propia `melora-net`, la única desde la que se alcanza la base de datos;
- la primera puesta en marcha;
- el traslado a otra máquina.

Cada parámetro está explicado en [`MeloraServer/deploy/PARAMETERS.md`](MeloraServer/deploy/PARAMETERS.md). El icono
es [`branding/melora-logo.png`](branding/melora-logo.png).

## Instalar la app

| plataforma | fichero del release | estado |
|---|---|---|
| Android | `Melora-<versión>.apk` | en uso a diario |
| Windows | `Melora-<versión>-setup.exe` | en uso a diario |
| Linux | `Melora-<versión>-x86_64.AppImage` | **se construye, pero nadie la ha probado todavía** |

Al abrir la app por primera vez, escribe la dirección de tu servidor y entra con tu cuenta. Las demás personas
entran con una invitación creada desde **Usuarios y acceso**.

> **Android, sólo si tenías instalada una versión anterior a la primera publicada aquí:** esa versión estaba firmada
> con otra clave, así que hay que desinstalarla una vez antes de instalar el APK nuevo. A partir de ahí, las
> actualizaciones se instalan encima.

## Servicios externos opcionales

Melora funciona sin ninguno de estos servicios. Cada uno añade algo, y se configura en el `environment` del compose.
Los detalles están en [`PARAMETERS.md`](MeloraServer/deploy/PARAMETERS.md).

| servicio | variables | servicios del compose | qué aporta | sin él |
|---|---|---|---|---|
| Last.fm | `MELORA_LASTFM_API_KEY` y `MELORA_LASTFM_SHARED_SECRET`, las dos o ninguna | `api` y `worker` | vinculación, *scrobbling*, «Loved»; con Pro, también material para los mixes | no se puede vincular Last.fm |
| ListenBrainz | `MELORA_LISTENBRAINZ_TOKEN` (un UUID de 36 caracteres) | `api` y `worker` | las canciones más escuchadas de cada artista, que dan mixes más variados y antes | los mixes salen igual, con menos material |
| MusicBrainz | `MELORA_MUSICBRAINZ_CONTACT` (un correo o una URL) | `worker`, no viene en el compose | identificar artistas y pistas con su MBID | se apaga esa capa de enriquecimiento |

### Last.fm

Desde diciembre de 2026, **Last.fm exige una suscripción Pro activa al dueño de la clave de API** para todo lo que no
sea *scrobbling*. Sin Pro:
- Siguen funcionando el *scrobbling* y «Now Playing».
- Quedan en pausa las recomendaciones de Last.fm y la sincronización de «Loved».
- Los «Me gusta» se guardan hasta que la clave tenga Pro, y entonces se envían.
- La app lo avisa en Perfil y en **Administración → Proveedores**.

Los mixes siguen generándose con el historial propio y con ListenBrainz.

La clave se obtiene registrando una aplicación en [last.fm/api](https://www.last.fm/api/account/create).
`MELORA_PUBLIC_URL` tiene que ser alcanzable desde el navegador de quien vincula su cuenta.

### ListenBrainz

El token es el de tu perfil de usuario en [listenbrainz.org](https://listenbrainz.org/settings/). Es un secreto: no
lo publiques ni lo pegues en un log. Las demás lecturas de ListenBrainz (artistas similares y etiquetas) no lo
necesitan.

## Datos de terceros, atribución y privacidad

Las recomendaciones usan datos de **[ListenBrainz](https://listenbrainz.org) y [MusicBrainz](https://musicbrainz.org)**,
dos proyectos de la [MetaBrainz Foundation](https://metabrainz.org):

- Los datos factuales de MusicBrainz son de dominio público. Las **etiquetas** (géneros) están bajo licencia
  **CC BY-NC-SA 3.0**.
- La app muestra la atribución en la pantalla de ListenBrainz y al pie de los mixes de género.
- MetaBrainz dice que el **uso personal de sus datos siempre será gratuito**. Si alguien usara Melora con fines
  comerciales, debería revisar las condiciones de [MetaBrainz](https://metabrainz.org/supporters/account-type) y
  apoyar al proyecto.
- El servidor respeta el límite de una petición por segundo por instancia y reparte su trabajo en el tiempo.

**Qué sale de tu servidor hacia MetaBrainz:**
- los nombres de los artistas y sus identificadores MBID;
- la IP de la instancia y su User-Agent, que MetaBrainz guarda en sus registros.

**Nunca sale** ningún identificador de usuario, ni el historial de una cuenta. Si administras una instancia para
otras personas, conviene mencionarlo en tu información de privacidad.

Last.fm sólo recibe datos de las cuentas que lo vinculan, y sólo los de esa cuenta.

Las licencias de las dependencias están en [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Para quien publica Melora

Esto lo hace **quien mantiene el proyecto**, no cada instancia.

- **Registrar Melora en MetaBrainz.** MetaBrainz pide a los autores de software libre que usan sus datos que se den
  de alta como *supporter*. Para proyectos de código abierto y sin ánimo de lucro, el nivel **Non-profit** no tiene
  coste.
  1. Crear una cuenta en [metabrainz.org](https://metabrainz.org).
  2. En [metabrainz.org/supporters/account-type](https://metabrainz.org/supporters/account-type), elegir el nivel
     **Non-profit**.
  3. Rellenarlo con el nombre del proyecto (Melora), la URL de este repositorio y una descripción breve del uso:
     un grafo de artistas similares, etiquetas y las canciones más escuchadas de cada artista, para generar mixes en
     instancias autohospedadas, a una petición por segundo como máximo.
  4. Hacerlo **antes de publicar una versión que use ListenBrainz**.

  **Estado: pendiente.** Melora todavía no está registrado.
- **Publicar una release.** Se hace subiendo una etiqueta `vX.Y.Z`. GitHub Actions construye las imágenes y las
  apps, y prepara las notas a partir de `docs/releases/`. Ver
  [ADR-0046](docs/decisions/0046-public-repository-and-release-pipeline.md).

## Desarrollo

- **Cliente:** Flutter 3.41.7. Desde `MeloraClient/`: `flutter pub get`, `flutter test`, `flutter run`.
- **Servidor:** Python 3.12 con `uv`. Ver [`MeloraServer/README.md`](MeloraServer/README.md).
- **Decisiones:** las de arquitectura están en [`docs/decisions/`](docs/decisions/), y las de producto en
  [`docs/discovery/open-questions.md`](docs/discovery/open-questions.md).
- **Mejoras:** las pendientes y las aceptadas están en [`docs/improvements.md`](docs/improvements.md).
- **Diseño:** los prototipos de la interfaz están en `Melora UI-UX Design/`.

Melora se ha construido con ayuda de agentes de Claude Code. Su configuración está en `.claude/`, y las reglas que
siguen están en `.claude/rules/`.

## Licencia

[GPL-3.0-or-later](LICENSE).

Melora descarga música de servicios de terceros. **Respetar sus condiciones y los derechos de autor de lo que
descargas es responsabilidad de quien instala y usa su servidor.**
