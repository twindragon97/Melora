# Importar un compose en ZimaOS: qué se sabe y con qué fuente

- Verificado: **2026-12-09**, sólo investigación web (sin acceso a un ZimaOS, sin credenciales).
- Para: ADR-0053 (`docs/decisions/0053-root-compose-importable-in-zimaos.md`), pieza 0b.
- Alcance: formato de la tienda `IceWhaleTech/CasaOS-AppStore`, código abierto `IceWhaleTech/CasaOS-AppManagement`,
  issues de `IceWhaleTech/ZimaOS`, y terceros.

## Medido en el ZimaOS del owner (2026-12-09, pieza 0a)

Cinco composes de prueba (no Melora), importados por el owner desde la interfaz de apps. Cada uno se comprobó antes
en Docker Desktop. Versión de ZimaOS: pendiente de anotar.

| prueba | qué lleva | resultado en ZimaOS |
|---|---|---|
| A | un servicio, literales, carpeta `/DATA/AppData/...`, `x-casaos` sólo en la raíz | importa, arranca; cambiar una variable y la ruta de la carpeta **guarda y recrea sin error** |
| B | dos servicios, `x-casaos` por servicio, `:ro`, `cap_drop`/`cap_add`, `security_opt`, `healthcheck`, `depends_on: service_healthy`, volumen con nombre | importa, arranca; cambiar variables en los dos servicios **guarda y recrea**; el `:ro` **se conserva** |
| C | red entre servicios, con salud | no concluyente: la salud no se ve en el registro |
| D | ídem, escribiendo el resultado en el registro, con `depends_on: service_healthy` | los dos servicios dependientes **no llegan a arrancar** |
| E | ídem sin `depends_on`, `start_period: 180s` en la base | **por nombre: `nc: bad address 'db'` siempre; con `links: [db]`: CONECTA** en cuanto la base está lista |

Lo que eso establece:

1. **ZimaOS reescribe el compose** al guardarlo (YAML copiado por el owner desde la pestaña YAML de B): añade
   `network_mode: bridge` a **cada servicio**, convierte `environment` a lista `CLAVE=valor`, quita `name:` del YAML
   visible y añade `hostname: ""` y `title.custom` a `x-casaos`.
2. **El `network_mode: bridge` se aplica de verdad** (E): los servicios van a la red puente por defecto de Docker, que
   **no resuelve nombres de servicio**. Un compose que conecte por nombre (`postgres`, `api`) **no funciona** en ZimaOS.
   `links:` sí da el nombre. Reproducido también en Docker Desktop con un override `network_mode: bridge`.
3. **La base tarda ~50-60 s en crearse** en ese equipo (`sync=17-26 s` en el checkpoint de `initdb`). Con un
   `healthcheck` de 5 s × 10 reintentos sin `start_period`, los servicios con `depends_on: service_healthy` **no
   arrancan** (D). Hace falta `start_period` amplio, o que los servicios no dependan de la salud para arrancar.
4. El error de edición de D-426 **no se reproduce** con A ni B: ni `x-casaos` por servicio ni `:ro` lo provocan.
5. Consecuencia de seguridad a revisar: en la red puente por defecto, **cualquier otro contenedor del equipo** alcanza a
   los de Melora por IP (ya no hay red propia del proyecto).

### Prueba F (2026-12-10): permisos de una carpeta `/DATA` que no existe

Un servicio con `user: "1000:1000"` monta `/DATA/AppData/melora-prueba-f/media`, que no existía, y trata de escribir.

| dónde | dueño de la carpeta creada | modo | uid 1000 escribe |
|---|---|---|---|
| Docker Desktop (Windows) | `0 0` | `drwxr-xr-x` | **NO** (`Permission denied`) |
| ZimaOS del owner | `0 0` | **`drwxrwxrwx`** | **SÍ** |

O sea: **en ZimaOS P2 no bloquea**. La carpeta nace de root, pero **abierta a todos** (0777, con cuenta de enlaces 1:
no es el comportamiento estándar del demonio, que crea 0755; lo hace la capa de ZimaOS o su sistema de ficheros).
En un Docker corriente sí bloquea. Consecuencia para el diseño: el compose de la raíz funciona en ZimaOS sin tocar el
entrypoint; para Docker genérico la pieza 1c (o una instrucción de crear las carpetas) sigue haciendo falta.

### Prueba G (2026-12-10): red propia del proyecto (`networks:`)

Tres servicios en una red `propia` declarada en el compose, sin `links`. Resultado en ZimaOS al importar:
**`RED-PROPIA: CONECTA por nombre`**. O sea, en la importación ZimaOS **respeta `networks:`** y no fuerza la red puente
(la opción 3 de D8 es viable al importar).

**Tras editar y guardar** (el owner cambió el puerto 18086 → 18087): guarda sin error, el contenedor `web` se recrea
(nuevo arranque de nginx a las 17:53:40) y `por-nombre` sigue en **`CONECTA por nombre`**. La red propia **sobrevive a
la edición**; ZimaOS no le impone `network_mode: bridge` cuando el compose declara `networks:`. (El YAML guardado no se
copió; la conclusión sale del comportamiento.)

## 0. Lo que más importa

1. **El gestor de ZimaOS 1.7+ no es público en su forma actual.** `CasaOS-AppManagement` (Go, público) es el gestor de
   CasaOS. ZimaOS **1.7.0** (julio de 2026) estrenó un gestor de apps nuevo con editor YAML y ficheros de sobrescritura
   generados. Comparten linaje: el error «extension x-casaos not found» de ZimaOS 1.7.0 [T1] coincide con
   ``extension `%s` not found`` del código público [O11]. Los dos mensajes que vio el owner (marcadores `<…>` y
   `generated override does not reproduce submitted Compose`) **no aparecen** en `service/errs.go` [O11] ni en ninguna
   búsqueda web exacta; **no se buscó** en el repositorio entero ni en el repositorio de la UI. El código Go es una
   pista, no una prueba de lo que hace ZimaOS.
2. Nada en el camino de interpolación leído del código público produce `-8000>` (§3.1). Lo más probable es que el
   formulario o gestor de ZimaOS parsee el compose por su cuenta. **Inferido.**
3. Para **una app de la tienda**, ZimaOS 1.8.1 guarda una sobrescritura generada (con `!reset`) en
   `/var/lib/casaos/apps/<app>/.zimaapp/package/docker-compose.override.yml` y **regenera** el compose a partir de
   plantilla + sobrescritura [T2]. Es **coherente** con la hipótesis del ADR sobre D-426, pero es un informe de usuario
   sin respuesta, y **qué hace de «plantilla» para un compose importado no tiene evidencia**. Coherente, no confirmado.
4. **Hay dos candidatos documentados** a romper la comprobación de D-426, y el boceto del ADR contiene los dos:
   - **`x-casaos` por servicio**: la spec oficial v2 lo declara **legacy** y lo elimina al construir [O1], y la API de
     ZimaOS 1.7.x **no lo devuelve** [X1]. D1 del ADR lo hace obligatorio.
   - **`:ro` en volúmenes**: el formulario de ZimaOS lo **pierde en silencio** al guardar o reabrir [X3].
5. La forma «literal» del ADR coincide con la tienda: contraseñas de base literales, etiquetas fijas, sin `${}`. Lo
   único que la tienda usa con `$` es `$AppID`, `$PUID`, `$PGID` y `$TZ`, sin llaves.

## 1. Fuentes

**Oficiales (IceWhaleTech / Zima):**

- [O1] Spec v2 de la tienda, «Compose and x-casaos»:
  https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppStore/main/docs/specs/compose-and-x-casaos.md
  (la misma doc en https://www.zimaspace.com/docs/developer/app-store-compose-x-casaos)
- [O2] Spec v2, índice: https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppStore/main/docs/specs/overview.md
- [O3] Immich en la tienda: https://github.com/IceWhaleTech/CasaOS-AppStore/blob/main/Apps/Immich/docker-compose.yml
- [O4] Linkwarden: https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppStore/main/Apps/Linkwarden/docker-compose.yml
- [O5] Docmost: https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppStore/main/Apps/Docmost/docker-compose.yml
- [O6] Nextcloud: https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppStore/main/Apps/Nextcloud/docker-compose.yml
- [O7] Jellyfin: https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppStore/main/Apps/Jellyfin/docker-compose.yml
- [O8] `CasaOS-AppManagement/service/compose_app.go`:
  https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppManagement/main/service/compose_app.go
- [O9] `CasaOS-AppManagement/service/compose_service.go`:
  https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppManagement/main/service/compose_service.go
- [O10] `CasaOS-AppManagement/common/constants.go`:
  https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppManagement/main/common/constants.go
- [O11] `CasaOS-AppManagement/service/errs.go`:
  https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppManagement/main/service/errs.go
- [O12] `CasaOS-AppManagement/service/utils.go`:
  https://raw.githubusercontent.com/IceWhaleTech/CasaOS-AppManagement/main/service/utils.go
- [O13] Notas de ZimaOS 1.7.0: https://www.zimaspace.com/docs/developer/v-1-7-0 (sólo leído el resumen vía búsqueda:
  «added native YAML support for a better configuration editing and parsing experience»).

**Terceros en sitio oficial** (issues de `IceWhaleTech/ZimaOS` escritas por usuarios; sólo cuentan como oficiales las
respuestas de PBK-B, que se presenta como nuevo desarrollador principal, o del personal):

- [T1] #569, regresión 1.7.0 del editor con `<br>` y `x-casaos`: https://github.com/IceWhaleTech/ZimaOS/issues/569
- [T2] #670, sobrescritura generada, 1.8.1: https://github.com/IceWhaleTech/ZimaOS/issues/670
- [T3] #328, nombre de proyecto en apps propias, 1.5.0: https://github.com/IceWhaleTech/ZimaOS/issues/328
- [T4] #195, petición de `.env` en la UI: https://github.com/IceWhaleTech/ZimaOS/issues/195
- [T5] #646, «Can't edit any app», 1.8.0 (ETag tras proxy, no relacionado): https://github.com/IceWhaleTech/ZimaOS/issues/646

**Terceros:**

- [X1] `chicohaager/zimapp`, convertidor compose → app de ZimaOS que valida «las reglas no documentadas de ZimaOS»,
  probado en ZimaOS 1.7.0-beta1 a 1.7.1-beta1 (README y `zimapp_core.py`): https://github.com/chicohaager/zimapp
- [X2] Blog KL Tech, «ZimaOS 1.7 Update: Fixing the Broken»:
  https://blog.kltechvideos.co.uk/2026/08/03/zimaos-1-7-update-fixing-the-broken/
- [X3] «Community Solution» en shop.zimaspace.com sobre `:ro` (alojada por Zima, contenido de la comunidad):
  https://shop.zimaspace.com/pages/zimaos-docker-read-only-volume-ro-compose
- [X4] Foro, «How come we cannot modify Docker Compose?»:
  https://community.zimaspace.com/t/how-come-we-cannot-modify-docker-compose/8959
- [X5] Foro, hilo de la 1.7.0 (pág. 2):
  https://community.zimaspace.com/t/zimaos-v1-7-0-release-the-nas-rabbit-hole-starts-here/9062?page=2

**Nota de método:** los fragmentos están **transcritos con la herramienta de lectura web**, que a veces resume o parte
las líneas; las líneas omitidas se marcan `# …`. Claves y valores son los del fichero, pero no son copias byte a byte.
Lo que dependa de un carácter exacto hay que releerlo en la URL.

## 2. Formato de la tienda (puntos 1 y 2 del encargo)

### 2.1 Cómo escriben los compose de varios servicios con base de datos

**Immich [O3]** (formato v2, el más reciente): `name: immich`, etiquetas fijas (`immich-server:v2.7.2`, base con
`@sha256:`), contraseña **literal** repetida en tres servicios, rutas **literales** sin `$AppID`, sintaxis corta de
volúmenes, **ningún `$`** y **ningún `x-casaos` por servicio**:

```yaml
name: immich
services:
  immich-server:
    image: ghcr.io/immich-app/immich-server:v2.7.2
    volumes:
      - /DATA/Gallery/immich:/usr/src/app/upload
      # …
    environment:
      DB_PASSWORD: postgres
      # …
    depends_on:
      - redis
      - database
  # …
  database:
    environment:
      POSTGRES_PASSWORD: postgres
      # …
    volumes:
      - /DATA/AppData/immich/pgdata:/var/lib/postgresql/data
x-casaos:
  id: org.icewhale.immich
  main: immich-server
  port_map: "2283"
  scheme: http
  index: /
  title:
    en_US: Immich
  # …
```

**Linkwarden [O4]** (formato v1/legacy, sigue en `main`): `name: linkwarden`, `postgres:16-alpine`,
`POSTGRES_PASSWORD: abc123` literal, `TZ: $TZ`, bind a `/DATA/AppData/$AppID/pgdata`, **`healthcheck`** con
`pg_isready`, y en el servicio principal **`depends_on` con `condition: service_healthy`**; `x-casaos` por servicio con
`envs`, `ports`, `volumes`.

**Docmost [O5]**: `name: docmost`, contraseña literal en `POSTGRES_PASSWORD` y dentro de `DATABASE_URL`, volúmenes en
sintaxis larga, `depends_on` en lista, sin `healthcheck`, `x-casaos` por servicio:

```yaml
  docmost-db:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: jcui51lw747yuuk4zrpm
      # …
    volumes:
      - type: bind
        source: /DATA/AppData/$AppID/pgdata
        target: /var/lib/postgresql/data
    x-casaos:
      envs:
        - container: POSTGRES_DB
        - container: POSTGRES_USER
        - container: POSTGRES_PASSWORD
      volumes:
        - container: /var/lib/postgresql/data
```

(La herramienta omitió los `description` localizados de estos bloques.)

**Nextcloud [O6]**: `name: nextcloud`, `image: nextcloud:33.0.3`, puertos en sintaxis larga (`target`/`published`),
`source: /DATA/AppData/$AppID/var/www/html`, `x-casaos` por servicio con `ports` y `volumes`.

**Jellyfin [O7]**: `PGID: $PGID`, `PUID: $PUID`, `TZ: $TZ`, `source: /DATA/AppData/$AppID/config`, imagen
`linuxserver/jellyfin:12.2ubu2604-ls53`, `x-casaos.envs` con `TZ`, `PUID`, `PGID`.

**Resumen de la muestra (5 apps):** ninguna usa `${...}`; todas fijan etiqueta; todas las que tienen base escriben la
contraseña literal; las variables que aparecen son `$AppID`, `$PUID`, `$PGID` y `$TZ`, **sin llaves**. Ninguna de las
cinco usa anclas, `configs:`, `profiles:` ni volúmenes con nombre. **La muestra no es exhaustiva**: la búsqueda en todo
el repositorio (grep.app) respondió 429 y la de GitHub exige sesión.

### 2.2 Variables que resuelve CasaOS (código público [O8][O9][O10])

- `LoadComposeAppFromConfigFile(appID, configFile)` añade al entorno de interpolación `AppID=<appID>` y
  `baseInterpolationMap()`, con `ProjectName: appID`.
- `baseInterpolationMap()` [O9]: `DefaultUserName` (`admin`), `DefaultPassword` (`casaos`), `PUID` (`1000`), `PGID`
  (`1000`), `TZ` (zona horaria del sistema); constantes en [O10].
- `NewComposeAppFromYAML` resuelve además `WEBUI_PORT` con un puerto libre al azar (comentario: se usa dos veces, en
  `published` y en `port_map`).
- `injectEnvVariableToComposeApp()` (en `Up` y `Create`) **añade** variables globales (`config.Global`) a cada
  servicio sólo si la clave no existe ya.

**Esto describe CasaOS.** Que ZimaOS 1.7+ resuelva igual estas variables en el camino de **importación** no tiene
evidencia directa. Que apps de la tienda que las usan se instalen en ZimaOS lo hace probable en el camino de la tienda.

### 2.3 Esquema de `x-casaos`

**Nivel superior [O1]** (spec v2): `id` (obligatorio, estilo dominio inverso), `main` (obligatorio, nombre de
servicio), `index`, `port_map` (obligatorio, **cadena**), `scheme` (`http`/`https`), `icon` (obligatorio, URL), `title`
(localizado, «should include `en_US`»), `tagline`, `description`, `thumbnail`, `screenshot_link`, `tips`
(`before_install`), `author`, `developer`, `category` (uno de Media, Productivity, Home, Networking, AI, Finance,
Social, Developer, Others), `architectures`, `version` (obligatorio, semver), `update_at`, `release_notes`, `website`,
`repo`, `support`, `docs`. Quedan en el compose construido `id`, `main`, `index`, `port_map`, `scheme`, `icon` y
`title`; el resto va a `meta.json`. Además: «compose must pass `docker compose config -q`», y la identidad sale de
`name` de nivel superior y de `x-casaos.id`.

[X1] añade, medido en 1.7.x: `port_map` **tiene que ser cadena**; con un entero la app desaparece de la cuadrícula sin
aviso. `icon` debe ser una URL alcanzable.

**Por servicio:** [O1] dice que «service-level `services.<name>.x-casaos` blocks are legacy and removed during v2 build
processing». En las apps v1 que siguen en la tienda [O4–O7] la forma es `envs`, `ports`, `volumes`, cada uno una lista
de `{container, description}`. [X1], en el código de actualización: «services.*.x-casaos -> NOT returned at all» por la
API de ZimaOS.

**Mayúsculas de la clave de idioma:** la spec v2 e Immich usan `en_US`; la constante de CasaOS es `en_us`
(`DefaultLanguage`) y #569 muestra `tips.before_install.en_us`; el ADR usa `en_us`. No hay evidencia de cuál exige el
importador de ZimaOS.

## 3. El importador (punto 3 del encargo)

### 3.1 `${VAR:-default}`: nada en el código público leído produce `-8000>`

Derivado de leer el código, **no ejecutado**. En `NewComposeAppFromYAML` [O8], la función de búsqueda de variables
devuelve **siempre `ok = true`**; si la variable no existe en el entorno devuelve el texto `"$KEY"`. Con la semántica de
compose-go, para `${X:-8000}` la variable cuenta como **definida**, el defecto se ignora y queda `$X`; en la segunda
carga (`LoadComposeAppFromConfigFile`) `$X` sin definir pasaría a vacío. El resultado sería `:8000` o un error al
parsear el puerto, **no** `-8000>`. No se vio con qué opciones llama a esa función el camino de importación (sólo que
`Apply` pasa `skipInterpolation = true` y `skipValidation = true`).

Conclusión firme: **en el código público no hay nada que dé `-8000>`**, así que el owner lo vio a través de otro
código. Conclusión probable: **en el código público un `${X:-defecto}` tampoco daría el defecto**. Las dos empujan a
escribir literales.

Terceros: [X1] trata cualquier `${VAR}` sin resolver como bloqueante («Compose files from the network almost always
expect a .env that ZimaOS does not ship»). [T4]: la UI guarda un único `docker-compose.yml`, sin `.env`.

### 3.2 `$` y `$$`

- [O12] `GenerateYAMLFromComposeApp` (`service/utils.go`) duplica los `$` **sólo en los valores de `environment`**
  (comentario: «it should duplicate all values that contains $. But for now, we only duplicate the env values»).
- [X1], medido en ZimaOS 1.7.0-beta1: la API **convierte `$$` en `$` al guardar el fichero**; su validador bloquea
  cualquier `$` literal en un valor.

Coherente con la regla «ningún `$`» del ADR.

### 3.3 `<texto>` como marcador de posición

- [T1] ZimaOS **1.7.0**: el editor muestra «Resolve YAML placeholder before saving: `<br>`» por un `<br>` dentro de
  `x-casaos.tips.before_install`. Quitar sólo esa etiqueta quita el error. PBK-B: «An issue with the application editor
  not parsing HTML `<br>` correctly has been resolved and is to be released» (sin versión).
- El mensaje no está en `errs.go` [O11]. No se buscó en el resto del repositorio ni en el de la UI.
- Lo que midió el owner (también en comentarios y en bloques de texto) va más allá de lo reportado en [T1], que era un
  campo de texto de `x-casaos`. El arreglo anunciado habla sólo de `<br>`; **no hay evidencia** de que deje de tratar
  `<palabra>` como hueco. La regla «ningún `<`» sigue justificada.

### 3.4 `generated override does not reproduce submitted Compose`

- **Ninguna aparición pública** de la cadena: búsqueda web exacta sin resultados, y no está en `errs.go` [O11].
- [T2], ZimaOS **1.8.1**, **app de la tienda** (HolyArrs), informe de usuario sin respuesta: el compose vivo está en
  `/var/lib/casaos/apps/<app>/docker-compose.yml`; ZimaOS lo **regenera** desde la plantilla de la tienda más una
  sobrescritura en `.zimaapp/package/docker-compose.override.yml`, que contiene, por ejemplo, `volumes: !reset []`
  seguido de la lista guardada. Esa sobrescritura sólo cambia desde los ajustes de la UI, y los montajes añadidos a
  mano **se pierden** en cada reconstrucción.
- [X1]: la pestaña YAML de ZimaOS es «a preview of the form», y «a finished compose cannot be typed into it». En la
  actualización por API, «HTTP 200 here means 'accepted' — nothing more», y el compose guardado muestra la definición
  nueva aunque nunca se haya aplicado.
- [X1]: la API **no devuelve** el `x-casaos` por servicio.
- [X3]: el formulario **no conserva `:ro`/`:readonly`** y lo quita en silencio al guardar o reabrir. Sin versión; la
  respuesta de IceWhale (2025-12-26) fue «future WebGUIs would have more editor options», y en agosto de 2026 seguía
  sin resolver. Describe una pérdida silenciosa, no un error.
- [X5]: tras 1.7.0, un usuario pregunta si ya no se puede modificar a la vez desde el panel «form» y desde el YAML
  (sin respuesta del personal).

**Lectura (inferida):** el editor convierte el compose en un modelo de formulario, genera desde él una sobrescritura
y comprueba que el resultado reproduce el compose enviado. Lo que el modelo **no sabe representar** rompe la igualdad.
Candidatos **documentados** que contiene el boceto del ADR:

1. `x-casaos` por servicio: no lo devuelve la API [X1].
2. `:ro`: el formulario lo pierde [X3]. El boceto tiene cuatro montajes `:ro` en `api`; los de `worker` no están
   enumerados.

No se sabe si el compose de D-426 llevaba alguno de los dos. Otros sospechosos, **sin evidencia**:
`cap_add`/`cap_drop`/`security_opt`, `healthcheck`, `depends_on.condition` y volúmenes con nombre.

**Recomendación para la pieza 0a:** probar primero un compose mínimo (sin `x-casaos` por servicio y sin `:ro`), editarlo,
y añadir construcciones de una en una.

### 3.5 Tabla de construcciones

| Construcción | Evidencia | Estado |
|---|---|---|
| `${VAR:-default}` | owner (medido); en el código público el defecto no se aplicaría (§3.1, derivado); [X1] lo bloquea | **no usar** |
| `<texto>` | owner (medido); [T1] en 1.7.0 | **no usar** |
| `$` / `$$` | [X1] 1.7.0-beta1 colapsa `$$`; [O12] sólo escapa en `environment` | **no usar**; `$AppID`/`$PUID`/`$PGID`/`$TZ` sin medir en importación |
| Anclas `&`/`*`/`<<:` | ninguna en la muestra; nada sobre el importador | **sin evidencia** |
| `configs:` | D-426 lo quitó y siguió fallando; nada más | **sin evidencia** |
| `profiles:` | [X1] lo deja pasar sin comentario; nada sobre ZimaOS | **sin evidencia** |
| `name:` | [O1] identidad; [O8] se respeta si existe, si no nombre aleatorio; [X1] «mandatory — that is the app ID and the directory name»; [T3] | **obligatorio y respetado** |
| Volúmenes con nombre | [O8] el código público los salta al crear carpetas (los tolera); [X1] los convierte a binds por compatibilidad, sin decir que ZimaOS los rechace; ninguna app de la muestra los usa | **sin evidencia**; medir en 0a |
| Rutas `/DATA/AppData/...` | 4 de 5 con `$AppID`; Immich con ruta literal | **convención de la tienda** |
| `restart: unless-stopped` | todas las de la muestra | **usado en la tienda** |
| `cap_drop`/`cap_add`/`security_opt` | ninguna en la muestra; [X1] los deja pasar | **sin evidencia** |
| `healthcheck` | Linkwarden; Immich (`redis`) | **usado en la tienda** |
| `depends_on: condition: service_healthy` | Linkwarden | **usado en la tienda** |
| `:ro` en volúmenes | [X3]: el formulario lo pierde en silencio | **sospechoso documentado** |
| `x-casaos` por servicio | [O1] legacy, se elimina en v2; [X1] la API no lo devuelve; sigue en apps v1 | **legacy oficial, sospechoso documentado** |
| `network_mode: service:x` | [X2] roto en 1.7.0, arreglado en 1.7.1 | no aplica a Melora |

## 4. Nombre de proyecto y volúmenes (punto 4 del encargo)

- Código público [O8][O9]: si el YAML trae `name:`, se respeta; si no, nombre aleatorio. El directorio es
  `<AppsPath>/<name>/docker-compose.yml` (`PrepareWorkingDirectory`, `ComposeYAMLFileName = "docker-compose.yml"`), y
  `LoadComposeAppFromConfigFile` usa ese nombre como `ProjectName`.
- ZimaOS: [T2] muestra `/var/lib/casaos/apps/<app>/docker-compose.yml`. En [T3] (1.5.0), PBK-B propone cambiar `name`
  en el compose como arreglo para apps que compartían proyecto. Según [X1] (1.7.x), `name:` es el ID de la app y el
  nombre del directorio.
- Con `name: melora`, por tanto, el proyecto debería llamarse `melora` y Docker crearía volúmenes `melora_<clave>`.
  **El prefijo `melora_` está inferido, no medido**: la pieza 0a debe comprobarlo con `docker volume ls`.
- Si en ese ZimaOS ya existe una app o proyecto `melora` (D-426 no registra con qué nombre se instaló), el ID chocaría.
  D-426 tampoco registra la versión de ZimaOS; el mensaje de marcadores apunta a 1.7.0 o posterior. La pieza 0a debe
  anotar la versión exacta.
- Para D4 (restore por SSH): la ruta del compose importado es, por las fuentes anteriores,
  `/var/lib/casaos/apps/<name>/docker-compose.yml`. Que ZimaOS reescriba ese fichero está documentado sólo para apps de la
  tienda [T2], así que leerlo es seguro, pero editarlo a mano podría no sobrevivir. Para un compose importado no hay
  evidencia.

## 5. Veredicto sobre la tabla «sin verificar» del ADR-0053

| Afirmación del ADR | Veredicto | Base |
|---|---|---|
| Las apps de la tienda escriben valores literales en `environment` y declaran por servicio `x-casaos.envs`, `ports`, `volumes` (lista de `container` + `description`) | **Confirmada para las apps v1, refutada como norma vigente.** Literales: sí en las 5. `x-casaos` por servicio: sí en Linkwarden, Docmost, Nextcloud y Jellyfin; **no** en Immich. La spec v2 lo declara legacy y la API de ZimaOS no lo devuelve | [O1][O3–O7][X1] |
| Usan `$PUID`, `$PGID`, `$TZ` y `$AppID` sin llaves, y CasaOS los resuelve | **Uso confirmado. Resolución confirmada sólo en CasaOS** (`baseInterpolationMap` + `AppID` + `WEBUI_PORT`); **sin evidencia** para el importador de ZimaOS 1.7+ | [O4][O5][O7][O8][O9] |
| Montan en `/DATA/AppData/$AppID/...` con sintaxis larga (`type: bind`) | **Parcialmente confirmada.** Sintaxis larga en Docmost, Nextcloud y Jellyfin; `$AppID` también en Linkwarden; Immich usa sintaxis corta y ruta literal `/DATA/AppData/immich/...` | [O3–O7] |
| Fijan la etiqueta de imagen y evitan `latest` | **Confirmada en la muestra** (5 de 5). La spec no lo exige, pero `version` es obligatorio | [O1][O3–O7] |
| Apps con base (p. ej. Immich) escriben la contraseña de la base literal | **Confirmada** (Immich `postgres`, Linkwarden, Docmost) | [O3][O4][O5] |
| Ninguna app usa anclas, `configs:` ni `profiles:` | **Sin evidencia exhaustiva.** Ningún contraejemplo en 5 apps, y no se pudo buscar en todo el repositorio | [O3–O7] |

**Hipótesis del ADR sobre D-426:** **coherente, no confirmada** (§3.4). Añade dos sospechosos concretos que el ADR no
lista y que el boceto contiene: `x-casaos` por servicio y `:ro`.

## 6. Consecuencias para el diseño (propuestas, no decisiones)

1. **Revisar D1 sobre `x-casaos` por servicio:** es legacy en la spec v2, la API de 1.7.x no lo devuelve, y 1.7.0 tuvo
   un error de editor con `x-casaos` [T1]. Si se mantiene, que la pieza 0a lo pruebe con y sin él.
2. **Añadir `:ro` a los sospechosos de D-426** y hacer la pieza 0a de forma incremental, empezando por un compose
   mínimo.
3. **`port_map` como cadena:** el boceto ya lo cumple, y [X1] informa de la desaparición silenciosa con un entero.
4. **`title` con `en_US`** como dice la spec v2, o medir cuál acepta el importador.
5. **Volúmenes con nombre:** ninguna app de la muestra los usa. La pieza 0a debe confirmar que se importan, se ven y
   **se editan** sin romper la comprobación de la sobrescritura.
6. **Restore en ZimaOS (D4):** no recomendar editar a mano `/var/lib/casaos/apps/...` mientras no se mida que ZimaOS no lo
   reescribe en un compose importado.

## 7. No hecho

- Búsqueda en todo `CasaOS-AppStore` de anclas, `configs:`, `profiles:` y volúmenes con nombre: grep.app respondió 429
  y la búsqueda de código de GitHub exige sesión.
- Búsqueda de los dos mensajes de error en todo `CasaOS-AppManagement` y en el repositorio de la UI (sólo se leyó
  `errs.go`).
- No se leyó el cuerpo completo de [O13] (notas de la 1.7.0).
- Nada medido en un ZimaOS real.
