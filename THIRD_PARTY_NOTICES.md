# Avisos de terceros

Melora se distribuye bajo GPL-3.0-or-later (ver `LICENSE`). Este documento enumera los componentes de terceros que
Melora distribuye o que sus imágenes de contenedor incorporan, con su licencia y, cuando la licencia lo exige, dónde
obtener su fuente. Los textos completos de cada licencia acompañan a cada paquete (en el archivo `LICENSE` de cada
paquete Dart, en el directorio `*.dist-info` de cada paquete Python y en `/usr/share/doc/*/copyright` dentro de las
imágenes). Los identificadores de licencia son SPDX.

Dónde se distribuye cada cosa:

- **api**: imagen de contenedor `melora-api`.
- **worker**: imagen de contenedor `melora-worker`.
- **cliente**: la aplicación Flutter (Android y Windows).
- **compose**: imagen de base de datos que usa el despliegue de ejemplo.

---

## 1. Imágenes del servidor

| Componente | Versión | Licencia | Dónde | Fuente |
|---|---|---|---|---|
| Debian GNU/Linux (base `python:3.12-slim`) | la de la etiqueta `python:3.12-slim` | varias (GPL, LGPL, BSD, MIT, etc.) | api, worker | Cada paquete indica su licencia en `/usr/share/doc/<paquete>/copyright` dentro de la imagen. Fuentes en https://sources.debian.org y https://deb.debian.org |
| CPython | 3.12.x (el de la imagen `python`) | PSF-2.0 | api, worker | https://www.python.org/downloads/source/ |
| pip (el de la imagen `python`, y el que `python -m venv` instala en `/opt/toolchain/ytdlp`) | el de la imagen | MIT; incluye sus propias copias de otras bibliotecas (rich, urllib3, certifi, etc.), con sus licencias en `pip/_vendor` | api, worker | https://github.com/pypa/pip |
| PostgreSQL client (`pg_dump`, `pg_restore`) | 16.x, del repositorio apt oficial de PostgreSQL | PostgreSQL | api | https://www.postgresql.org/ftp/source/ |
| FFmpeg (paquete `ffmpeg` de Debian) y sus bibliotecas | la de Debian de la base | LGPL-2.1-or-later y GPL-2.0-or-later (según módulos; la compilación de Debian habilita componentes GPL) | worker | https://sources.debian.org/src/ffmpeg/ y https://ffmpeg.org/download.html |
| yt-dlp | 2026.8.19 | Unlicense | worker (entorno virtual aislado en `/opt/toolchain/ytdlp`) | https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs (scripts del solucionador de desafíos) | 0.8.0 | Unlicense AND MIT AND ISC | worker (mismo entorno) | https://github.com/yt-dlp/ejs |
| Deno (paquete `deno` de PyPI, que trae el binario) | 2.9.7 | MIT | worker (mismo entorno) | https://github.com/denoland/deno |
| PostgreSQL (imagen oficial `postgres:16-alpine`) | 16.x (Alpine) | PostgreSQL (servidor); Alpine y sus paquetes bajo sus propias licencias | compose (no se construye ni redistribuye desde este repositorio; se descarga del registro oficial) | https://www.postgresql.org/ftp/source/ y https://git.alpinelinux.org/aports/ |

Notas:

- `uv` (0.12, Apache-2.0 OR MIT) y `build-essential` sólo existen en la etapa de construcción y no llegan a las
  imágenes finales.
- La imagen `api` no contiene FFmpeg, yt-dlp ni Deno; la imagen `worker` no contiene el cliente de PostgreSQL.
- El servidor invoca FFmpeg y yt-dlp únicamente como procesos separados, no los enlaza ni los importa.

---

## 2. Dependencias de Python del servidor (api y worker)

Se instalan con `uv sync --frozen --no-dev`, por lo que son las del bloqueo `MeloraServer/uv.lock`. Se tomaron las
dependencias de ejecución: la clausura transitiva del paquete raíz en `uv.lock` (incluidas las del extra
`uvicorn[standard]`), excluyendo el grupo `dev` (pytest, pytest-asyncio). Versiones: las del bloqueo.

| Paquete | Versión | Licencia |
|---|---|---|
| alembic | 1.20.0 | MIT |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.15.1 | MIT |
| argon2-cffi | 23.1.0 | MIT |
| argon2-cffi-bindings | 26.1.0 | MIT |
| asyncpg | 0.31.0 | Apache-2.0 |
| certifi | 2026.7.22 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| fastapi | 0.141.1 | MIT |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httptools | 0.8.0 | MIT |
| httpx | 0.28.1 | BSD-3-Clause |
| idna | 3.20 | BSD-3-Clause |
| mako | 1.4.3 | MIT |
| markupsafe | 3.0.3 | BSD-3-Clause |
| pillow | 13.0.0 | MIT-CMU |
| pycparser | 3.0 | BSD-3-Clause |
| pydantic | 2.13.5 | MIT |
| pydantic-core | 2.46.5 | MIT |
| python-dotenv | 1.2.3 | BSD-3-Clause |
| pyyaml | 6.0.3 | MIT |
| requests | 2.34.2 | Apache-2.0 |
| sqlalchemy | 2.0.54 | MIT |
| starlette | 1.7.0 | BSD-3-Clause |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.4 | MIT |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.53.0 | BSD-3-Clause |
| uvloop | 0.22.1 | MIT OR Apache-2.0 (dudosa: ver §6) |
| watchfiles | 1.3.0 | MIT |
| websockets | 17.1 | BSD-3-Clause |
| ytmusicapi | 1.12.3 | MIT |

Código fuente: cada paquete está en PyPI (`https://pypi.org/project/<nombre>/`) y en el repositorio que indica su
metadato. Ningún paquete de esta lista tiene licencia GPL.

Bibliotecas nativas dentro de ruedas: las ruedas manylinux de `cryptography` incorporan OpenSSL (Apache-2.0) y las de
`pillow` incorporan bibliotecas de imagen (libjpeg, libpng, libwebp, entre otras, con licencias permisivas). Su
inventario individual no se ha hecho aquí; sus avisos viajan en el directorio `licenses/` de cada `*.dist-info`.

`certifi` es MPL-2.0 (copyleft de archivo): se distribuye sin modificar; su fuente está en
https://github.com/certifi/python-certifi.

---

## 3. Cliente Flutter

Origen: `MeloraClient/pubspec.lock`. Se tomó la clausura de dependencias de ejecución partiendo de las dependencias
directas de `dependencies:` de `pubspec.yaml`, recorriendo el `pubspec.yaml` de cada paquete en la ruta que da
`.dart_tool/package_config.json`. Se excluyeron `dev_dependencies` y los paquetes que sólo entran por `test` y
`flutter_test` (analizador, cobertura, servidor de pruebas, etc.), que no forman parte de la aplicación. La licencia de
cada paquete se determinó por el texto de su archivo `LICENSE`. El bloqueo es multiplataforma, así que la lista
incluye las implementaciones por plataforma (Android, iOS, Linux, macOS, web, Windows) aunque el cliente distribuido
sólo use las de su plataforma. Total: 112 paquetes.

### 3.1 Componentes destacados

| Componente | Versión | Licencia | Notas |
|---|---|---|---|
| Flutter SDK y motor (`flutter`, `flutter_localizations`, `flutter_web_plugins`, `sky_engine`) | el SDK con el que se compila | BSD-3-Clause | https://github.com/flutter/flutter. Los dos paquetes del SDK sin archivo `LICENSE` propio se cubren con el del SDK (ver §6) |
| media_kit | 1.2.6 | MIT | https://github.com/media-kit/media-kit |
| media_kit_libs_windows_audio | 1.0.9 | MIT (el paquete) | Contiene libmpv (LGPL-2.1-or-later) y FFmpeg para Windows; ver §3.3 |
| just_audio_media_kit | 2.1.0 | Unlicense (dominio público) | Determinado por el texto del `LICENSE` |
| just_audio | 0.10.6 | Apache-2.0 | |
| audio_service | 0.18.19 | MIT | |
| audio_service_win | 0.1.0 (vendorizado y parcheado) | MIT | Ver §4 |
| Plus Jakarta Sans (fuente incluida en `assets/fonts`) | la de los archivos `.ttf` | OFL-1.1 | Texto en `MeloraClient/assets/fonts/OFL.txt` |

### 3.2 Resto de paquetes Dart, agrupados por licencia

**MIT (24):** archive 4.5.1, audio_service 0.18.19, audio_service_platform_interface 0.1.3, audio_service_web 0.1.4,
audio_service_win 0.1.0, audio_session 0.2.4, dio 5.11.1, dio_web_adapter 2.2.2, flutter_cache_manager 3.5.0,
flutter_riverpod 3.3.2, image 4.12.0, just_audio_platform_interface 4.6.0, just_audio_web 0.4.16, media_kit 1.2.6,
media_kit_libs_windows_audio 1.0.9, posix 6.5.2, riverpod 3.3.2, safe_local_storage 2.0.6, state_notifier 1.0.0,
synchronized 3.4.0+1, universal_platform 1.1.0, uri_parser 3.0.2, uuid 4.6.0, yaml 3.1.4.

**BSD-3-Clause (72):** args 2.7.0, async 2.13.1, characters 1.4.1, code_assets 1.2.1, collection 1.19.1,
cross_file 0.3.5+5, crypto 3.0.7, ffi 2.2.0, ffi_leak_tracker 0.1.2, file 7.0.1, file_selector_linux 0.9.4+1,
file_selector_macos 0.9.5+1, file_selector_platform_interface 2.7.0, file_selector_windows 0.9.3+6, fixnum 1.1.1,
flutter (SDK), flutter_plugin_android_lifecycle 2.0.35, flutter_secure_storage 11.2.0,
flutter_secure_storage_darwin 0.4.3, flutter_secure_storage_linux 3.0.3,
flutter_secure_storage_platform_interface 2.1.1, flutter_secure_storage_web 2.1.1,
flutter_secure_storage_windows 4.2.2, go_router 17.5.0, hooks 2.0.2, http 1.6.0, http_parser 4.1.2,
image_picker_for_web 3.1.1, image_picker_linux 0.2.2, image_picker_macos 0.2.2+1,
image_picker_platform_interface 2.11.2, image_picker_windows 0.2.2, intl 0.20.2, jni 1.0.3, jni_flutter 1.0.3,
jni_util 1.0.0, js 0.7.2, logging 1.3.0, meta 1.17.0, mime 2.1.0, objective_c 9.5.0, package_config 2.2.0, path 1.9.1,
path_provider 2.1.6, path_provider_android 2.3.1, path_provider_foundation 2.6.0, path_provider_linux 2.2.2,
path_provider_platform_interface 2.1.3, path_provider_windows 2.3.0, platform 3.1.6, plugin_platform_interface 2.1.8,
pub_semver 2.2.1, record_use 0.6.0, share_plus 13.3.1, share_plus_platform_interface 7.2.0, source_span 1.10.2,
stack_trace 1.12.1, string_scanner 1.4.1, term_glyph 1.2.2, typed_data 1.4.0, url_launcher 6.3.3,
url_launcher_android 6.3.30, url_launcher_ios 6.4.2, url_launcher_linux 3.2.3, url_launcher_macos 3.2.6,
url_launcher_platform_interface 2.3.2, url_launcher_web 2.4.3, url_launcher_windows 3.1.6, vector_math 2.2.0,
web 1.1.1, win32 6.4.0, xdg_directories 1.1.0.

**Apache-2.0 (8):** clock 1.1.2, image_picker 1.2.4, image_picker_android 0.8.13+17, image_picker_ios 0.8.13+10,
just_audio 0.10.6, material_color_utilities 0.13.0, rxdart 0.28.0, sky_engine (SDK).

**BSD-2-Clause (5):** sqflite 2.4.2+1, sqflite_android 2.4.2+3, sqflite_common 2.5.8, sqflite_darwin 2.4.2,
sqflite_platform_interface 2.4.0.

**Unlicense (1):** just_audio_media_kit 2.1.0.

**Sin archivo de licencia propio, parte del SDK de Flutter (2):** flutter_localizations, flutter_web_plugins.

Código fuente: todos los paquetes están en https://pub.dev/packages/<nombre> y en el repositorio que indica su
`pubspec.yaml`. Ninguno de esta lista es GPL ni LGPL.

### 3.3 Bibliotecas nativas de media_kit en Windows

`media_kit_libs_windows_audio` 1.0.9 descarga en la compilación un archivo `mpv-dev-x86_64-20230924-git-652a1dd.7z`
(libmpv y FFmpeg para audio, compilación mínima) desde
https://github.com/media-kit/libmpv-win32-audio-build/releases/tag/2023-09-24 e incluye las DLL en el cliente de
Windows. Licencia de libmpv: LGPL-2.1-or-later. FFmpeg incluido: LGPL-3.0-or-later, verificado en el binario
`libmpv-2.dll` (declara «LGPL version 3 or later» y está configurado con `--enable-version3`, sin `--enable-gpl` ni
`--enable-nonfree`).

Versiones exactas, leídas dentro de `libmpv-2.dll`: mpv `v0.36.0-403-g652a1dd907` y FFmpeg `n6.0`.

Fuente: libmpv, https://github.com/mpv-player/mpv/commit/652a1dd907 ; FFmpeg, https://ffmpeg.org/releases/ffmpeg-6.0.tar.xz ; scripts de compilación
exactos de este binario, https://github.com/media-kit/libmpv-win32-audio-build y
https://github.com/media-kit/libmpv-win32-audio-cmake.

La página de licencias del cliente de Windows muestra el aviso de cada una junto con los textos completos de la
LGPL-2.1 (libmpv) y de la LGPL-3.0 y la GPL-3.0 (FFmpeg). En Android no se distribuyen y no aparecen.

Al ser LGPL y enlazarse dinámicamente (DLL), el usuario puede sustituirlas por otra compilación compatible.

---

## 4. Código vendorizado

`MeloraClient/third_party/audio_service_win`: copia de `audio_service_win` 0.1.0 (pub.dev,
https://github.com/HemantKArya/audio_service_win), licencia MIT, Copyright (c) 2025 Hemant KArya. Contiene los
cambios descritos en `MeloraClient/third_party/audio_service_win/MELORA_PATCH.md` (no desregistrar el manejador de
canal en el destructor; obtener los controles multimedia del sistema desde la ventana de la aplicación en lugar de un
`MediaPlayer`). Su `LICENSE` original se conserva en esa carpeta. Es la única subcarpeta de `third_party/`.

---

## 5. Recuento por bloque

| Bloque | Componentes |
|---|---|
| 1. Imágenes del servidor | 9 filas (la de la base Debian agrupa muchos paquetes) |
| 2. Dependencias de Python | 38 |
| 3. Cliente Flutter (paquetes Dart) | 112, más libmpv/FFmpeg nativos y la fuente |
| 4. Vendorizado | 1 |

---

## 6. Método y lo que no se pudo determinar

Método:

- Imágenes: lectura de `MeloraServer/Dockerfile`, `MeloraServer/toolchain/ytdlp-requirements.txt` y
  `MeloraServer/deploy/docker-compose.yml`. Las versiones de yt-dlp, yt-dlp-ejs y Deno son las fijadas en ese
  requirements. No se construyó ninguna imagen, así que las versiones de paquetes de Debian y de PostgreSQL 16.x son
  las que resuelva la construcción.
- Python: clausura de dependencias desde `uv.lock` (grupo `dev` excluido); la licencia de cada paquete se leyó de los
  metadatos (`License-Expression`, `License` o clasificadores) instalados en el entorno de desarrollo del servidor.
- Dart: ver §3.
- Vendorizado: `MELORA_PATCH.md` y `LICENSE` de la carpeta.

No determinado o dudoso:

1. **yt-dlp-ejs 0.8.0**: resuelto. Su metadato dentro de la imagen `worker`
   (`/opt/toolchain/ytdlp/lib/python3.12/site-packages/yt_dlp_ejs-0.8.0.dist-info/METADATA`) declara
   `License-Expression: Unlicense AND MIT AND ISC`: el paquete es Unlicense y el JavaScript que incorpora es meriyah
   (ISC) y astring (MIT).
2. **uvloop 0.22.1**: sólo se instala en Linux (no está en el entorno de Windows de desarrollo); la licencia
   MIT OR Apache-2.0 se da por conocimiento del proyecto, no por lectura de metadatos locales.
3. Los metadatos de los paquetes Python se leyeron del entorno de desarrollo, cuyas versiones de algunos paquetes
   difieren ligeramente del bloqueo (por ejemplo httptools, python-dotenv, pyyaml, websockets); las versiones
   publicadas arriba son las del bloqueo y no se han releído sus licencias exactas.
4. **FFmpeg de Debian (worker)**: la combinación exacta de licencias depende de las opciones de compilación de Debian;
   se declara el peor caso (GPL-2.0-or-later) y los avisos definitivos están en la imagen.
5. **FFmpeg dentro de libmpv para Windows**: resuelto. El binario declara «LGPL version 3 or later» y lleva
   `--enable-version3` sin `--enable-gpl` ni `--enable-nonfree`: LGPL-3.0-or-later.
6. Los paquetes del SDK de Flutter se declararon BSD-3-Clause por la licencia del SDK, no por un `LICENSE` en cada uno
   (dos no lo tienen y `sky_engine` se detectó como Apache-2.0 por su archivo).
7. Bibliotecas nativas incrustadas en las ruedas de Python (OpenSSL, libjpeg, libwebp, etc.) no inventariadas una a
   una.
8. El cliente de Android: las bibliotecas nativas que añada el SDK de Flutter o Gradle (motor de Flutter, AndroidX, Kotlin) no se
   han inventariado aquí.
9. Las versiones exactas de Debian, CPython y PostgreSQL 16 de las imágenes dependen del momento de construcción.

Nota de riesgos de licencia: Melora es GPL-3.0-only. Las dependencias permisivas (MIT, BSD, Apache-2.0, ISC) son
compatibles. Apache-2.0 es compatible con GPL-3.0 (no con GPL-2.0-only). Las LGPL (libmpv, FFmpeg) se enlazan
dinámicamente. No se ha encontrado ninguna dependencia GPL enlazada en el código de Melora; la única presencia GPL
posible es el FFmpeg de Debian en la imagen `worker`, que se ejecuta como proceso separado.
