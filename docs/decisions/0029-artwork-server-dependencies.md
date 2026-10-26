# ADR-0029: Dependencias del servidor para las carátulas (M27, pieza A2a)

- Status: Accepted (owner, 2026-10-26, D-249)
- Date: 2026-10-25
- Pieza: A2a de `docs/specifications/m27-artwork.md` (fila de la tabla de piezas, §1.4, [DA-7])
- Relacionado: ADR-0007 §3 (lo escribe A1, con [DA-7]), ADR-0010 §3.5 (dependencias fijadas en
  `uv.lock`), auditoría `docs/quality/m27-design-audit.md` M4,
  `docs/discovery/artwork-placeholder-research.md`.

> **Aviso para quien acepte este ADR:** la versión exacta de Pillow **no está verificada contra PyPI**.
> Quien escribió el ADR no tenía acceso a la red. El campo §1.4 queda para rellenarlo con el
> procedimiento de §1.5 **antes** de la aceptación del owner. Todo lo demás está medido en el árbol o
> argumentado.

## Context

M27 hace que la API descargue miniaturas y portadas de la CDN de Google, las decodifique, calcule un
BlurHash 4 × 3 sobre la miniatura reducida a 32 px y genere derivados (§1.4, §1.5, §1.7). Hoy:

- `MeloraServer/pyproject.toml:14-33` no tiene ninguna biblioteca de imagen. `httpx` sí está (`:32`).
- Las dos imágenes salen de `python:3.12-slim` (`Dockerfile:23` y `:62`), Debian con glibc, sobre
  linux/amd64 (`Dockerfile:13-17`). La etapa `builder` instala `build-essential` (`:34-36`). `api` y
  `worker` comparten el venv de `runtime-base` (`:77`).
- Convención del proyecto (`pyproject.toml:8-13`, ADR-0010 §3.5): en el manifiesto van rangos, y el pin
  exacto con hashes lo hace `uv.lock`, que el Dockerfile instala con `uv sync --frozen`.
- La auditoría (M4) pide fijar una versión reciente de Pillow y reconstruir la imagen con cada parche
  de seguridad de los decodificadores. [DA-7] deja escrito el riesgo aceptado: se decodifica en hilos,
  dentro de la API.

Este ADR **sólo elige dependencias**. Dónde y cómo se decodifica es [DA-7], y A1 lo lleva a ADR-0007 §3
(spec línea 819).

## 1. Pillow

### 1.1 Opciones consideradas
1. **Pillow**, con las ruedas oficiales.
2. pyvips (libvips). Es más rápido con imágenes grandes, pero necesita libvips del sistema en la imagen,
   y eso es una superficie de C mayor. Nuestras imágenes son de 2 MiB como mucho, así que la velocidad
   no aporta nada.
3. Decodificar fuera de Python con un binario externo. Descartado por [DA-7]: sería un subsistema nuevo.

**Decisión: Pillow.**

### 1.2 Licencia
Pillow se distribuye con la licencia histórica de PIL, una licencia permisiva de tipo HPND. En las
versiones recientes, los metadatos la declaran con el identificador SPDX **MIT-CMU**. Las dos permiten
usarla y redistribuirla en la imagen sin obligaciones de copyleft. Las bibliotecas que vienen dentro
de la rueda también son permisivas:
- libjpeg-turbo: IJG/BSD;
- libwebp: BSD-3;
- libpng: licencia libpng;
- zlib: licencia zlib;
- el resto, de tipo BSD/MIT.

Esto es compatible con ADR-0013. **S-ops** copia la línea `License` de los metadatos de la versión
instalada en su informe.

### 1.3 Ruedas y bibliotecas de sistema
- Pillow publica ruedas `manylinux` (glibc) para CPython 3.12 en x86_64 y aarch64. `python:3.12-slim`
  es glibc, así que se instala la rueda y no se compila nada.
- Las ruedas oficiales **traen dentro** libjpeg-turbo, libpng, libwebp y zlib (en `pillow.libs/`).
  **La imagen no necesita paquetes `apt`** para JPEG/PNG/WebP. El libwebp del sistema Debian, si
  existiera, no es el que usa Pillow.
- Corolario para la política de parches: **un parche de libwebp/libjpeg/libpng llega con una versión
  nueva de Pillow**, no con `apt upgrade`. Reconstruir sin cambiar la versión de Pillow no recoge ese
  parche.
- **Riesgo de degradación silenciosa (obligación de S-ops):** el `builder` tiene `build-essential`.
  Si uv resolviera Pillow a un sdist, lo compilaría sin las cabeceras de libwebp. La compilación no
  fallaría y `features.check('webp')` daría `False`. S-ops lo cierra con
  `[tool.uv] no-build-package = ["pillow"]` en `pyproject.toml` (o un mecanismo equivalente que haga
  fallar la construcción) y comprueba que `uv.lock` tiene la rueda `cp312-…-manylinux…_x86_64` con su
  hash.
- **Comprobación (S-ops pega la salida), dentro de la imagen `api`**:
  `python -c "from PIL import features, __version__ as v; print(v, features.check('webp'), features.version('webp'), features.version('jpg'), features.version('zlib'))"`.
  Tiene que salir la versión de §1.4 y `True`, y quedan registradas las versiones de libwebp y
  libjpeg-turbo que vienen dentro.
- Pillow también llega a la imagen `worker`, porque comparte el venv de `runtime-base`. No hace daño:
  el worker no lo importa. Separarlo costaría un segundo venv, y hoy no hay motivo para ello.

### 1.4 Versión fijada
| campo | valor |
|---|---|
| Línea mínima defendible | **Pillow ≥ 13.0.0**. Comprobado por el orquestador el 2026-10-25: 13.0.0 salió el **2026-10-16** (notas oficiales, [pillow.readthedocs.io 13.0.0](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html), [GitHub release](https://github.com/python-pillow/Pillow/releases/tag/13.0.0)) y corrige varias CVE altas y medias en decodificadores (WMF/EMF, SPIDER, PDF, TIFF, APNG, BMP…). Según prensa de seguridad (no primaria) también corrige CVE críticas de EPS y FlashPix en ≤ 12.3.0. Ninguno de esos formatos entra con `formats=["JPEG","PNG","WEBP"]`, pero no hay 12.x posterior a 12.3.0, así que 13.0.0 es el suelo. Exige Python ≥ 3.11; la imagen es 3.12. |
| **Versión exacta** | **13.0.0** (la última estable el 2026-10-25; no se encontró 13.0.1). S-ops comprueba en PyPI y en los avisos de GitHub que siga sin avisos abiertos el día que la instala (§1.5) |
| En `pyproject.toml` | `"pillow>=13.0.0,<14.0"` (convención de `:8-13`) |
| En `uv.lock` | exactamente `13.0.0`, con los hashes de las ruedas |
| **Aviso abierto en 13.0.0 (comprobado 2026-10-26 por S-ops)** | GHSA-654x-cwwv-5j9c (media, 2026-10-19): «Arrow export leaks stale heap memory when PILLOW_ALIGNMENT > 1», rango 11.2.1–13.0.0, **sin versión corregida**. Decisión del orquestador: **se acepta** porque M27 no lo alcanza: no usa la exportación Arrow (`__arrow_c_array__`) ni fija `PILLOW_ALIGNMENT`. Condición para S4a: ningún código llama a la interfaz Arrow y `PILLOW_ALIGNMENT` no se define en el entorno de `api`. Disparador: subir en cuanto salga una 13.0.x que lo corrija. |

### 1.5 Cómo se elige y se comprueba la versión
1. En `https://pypi.org/project/pillow/#history`, la última versión estable (no `rc`).
2. En `https://github.com/python-pillow/Pillow/security/advisories` y en las notas de versión
   (`https://pillow.readthedocs.io/en/stable/releasenotes/`), comprobar que ningún aviso afecta a esa
   versión. Prestar atención a los de JPEG/PNG/WebP y a los de las bibliotecas que vienen dentro
   (precedente: CVE-2023-4863 en libwebp, corregido en Pillow 10.0.1).
3. Escribir la versión y los enlaces consultados en §1.4 de este ADR, y la fecha de la consulta.
4. S-ops resuelve el lock con esa versión y pega la salida de la comprobación de §1.3.

### 1.6 Política de actualización (desarrolla [DA-7])
- Cuando sale una versión de Pillow con un arreglo de seguridad (propio o de libwebp, libjpeg-turbo,
  libpng o zlib), se sube el pin en `uv.lock` y se **reconstruyen `api` y `worker`** con
  `docker compose build --pull`. `--pull` hace falta porque `python:3.12-slim` es una etiqueta móvil
  y así también entran los parches de la base. Después se repite la comprobación de §1.3.
- Una versión mayor nueva de Pillow no se adopta automáticamente: se revisa §1.3 y la lista de
  formatos de §1.4 de la spec.
- D1 lo escribe en el README del servidor, como pide [DA-7].

## 2. Codificador de BlurHash

### 2.1 Primero, separar dos cosas
La investigación (`artwork-placeholder-research.md:136`) dice que el ecosistema está maduro, «Python
con la implementación de Wolt». Eso habla del **algoritmo**: es público, estable, MIT, y tiene
decodificadores verificados en Flutter. Este apartado decide otra cosa: **qué codificador se envía**.

### 2.2 Opciones
| | `blurhash-python` (Wolt) | `blurhash` (Python puro) | Propio |
|---|---|---|---|
| Licencia | MIT | MIT | Nuestra (se porta desde la referencia MIT de `woltapp/blurhash` y se conserva el aviso) |
| Mantenimiento | 1.2.2, ene-2024 (research doc, [T: PyPI]) | 1.1.5, ago-2025 (ídem), un mantenedor | Lo mantenemos nosotros: el formato no cambia |
| Código nativo | Extensión C, compilada o en rueda | No | No |
| Superficie de ataque | Recibe **píxeles ya decodificados**, no bytes comprimidos, así que *no* es «otro decodificador de datos no confiables». El argumento en contra es el mantenimiento y la compilación nativa, no el riesgo de decodificar | Ídem, sin C | Ídem, sin C |
| Velocidad a 32 × 32, 4 × 3 | < 1 ms | ~5-10 ms | ~3-5 ms con tablas de coseno y sRGB→lineal precalculadas para 32 px |
| Determinismo | Sí | Sí | Sí, y lo fijan nuestras pruebas |
| Dependencias | Ninguna (acepta Pillow) | Ninguna | Sólo Pillow, que ya hace falta para obtener los píxeles |

Las velocidades son estimaciones, no medidas: 32 · 32 · 12 = 12 288 productos por imagen.

### 2.3 Decisión: **implementación propia**, sólo con lo que pide la spec
- Un módulo de unas 80 líneas, `media/blurhash.py` (S4a). Codifica una imagen RGB de 32 × 32 a 4 × 3
  componentes (28 caracteres) y no tiene parámetros que nadie usa. No necesita nada aparte de Pillow.
- Motivos:
  - el formato está congelado y la variante que usamos es fija, así que una dependencia no aporta
    mantenimiento real;
  - evita una extensión C con su compilación en el `builder`;
  - la regla de `code-style.md` dice: «no introducir una dependencia para funcionalidad trivial»;
  - el paquete en Python puro no gana nada frente al propio y añade un mantenedor externo.
- **Condición de S4a:** las pruebas unitarias comparan con **vectores de referencia** del repositorio
  `woltapp/blurhash` (imagen → hash esperado). Como el codificador de referencia trabaja a tamaño
  completo, el vector se toma de la referencia ejecutada sobre la misma imagen de 32 × 32. También se
  comprueba que dos ejecuciones dan la misma cadena y que la longitud es 28. Se conserva el aviso MIT
  si se porta código, no sólo la idea.
- Plan B, si la prueba contra la referencia no sale en S4a: `blurhash` (Python puro, MIT), fijado en
  `uv.lock`, sin volver a abrir este ADR.

### 2.4 Consecuencia que hay que decir: el codificador retiene el GIL
[DA-7] dimensiona `image_cpu` (4 hilos) partiendo de que «Pillow suelta el GIL al decodificar». Esto
**no vale para el codificador de BlurHash**, que en Python puro retiene el GIL los ~3-5 ms que tarda.
Con el escritor por lotes y la cola acotada de §1.5 sigue siendo aceptable. Aun así, S4a lo **mide**
(tiempo por hash) y lo anota. Si pasara de ~10 ms, se reconsidera la extensión de Wolt.

## 3. httpx (ya está; verificado, sin dependencia nueva)

Medido en el árbol el 2026-10-25:
- `uv.lock:534-535`: **httpx 0.28.1**. `uv.lock:485-486`: **httpcore 1.0.9**. El venv
  (`.venv/Lib/site-packages/httpx-0.28.1.dist-info`) coincide.
- **`sni_hostname` está soportado:** `httpcore/_async/connection.py:107` lo lee de
  `request.extensions` y `:151` lo pasa como `server_hostname` a la negociación TLS. Por tanto, se
  conecta a la IP ya validada y se sigue verificando el certificado contra el nombre real. El rango
  `httpx>=0.27,<1.0` (`pyproject.toml:32`) lo garantiza: existe desde 0.23.
- **La otra vía de §1.3 de la spec es más cara de lo que parece:** `httpx.AsyncHTTPTransport` expone
  `socket_options` pero **no** `network_backend` (`httpx/_transports/default.py:292-310`). Un
  `AsyncNetworkBackend` propio (`httpcore/_backends/base.py:81-82`) obliga a escribir un transporte
  propio sobre `httpcore.AsyncConnectionPool(network_backend=…)`, o a tocar el `_pool` privado.
- **Recomendación para S3:** usar `sni_hostname` (API pública). La URL va a la IP comprobada (IPv6
  entre corchetes), con la cabecera `Host` explícita y `extensions={"sni_hostname": host}`, y `verify`
  se deja como está. S3 ya no tiene que verificar el soporte. Sólo le queda una prueba: que un
  certificado de otro nombre se rechace.

## Consequences

### Positive
- Una sola dependencia nueva (Pillow), con licencia permisiva y bibliotecas dentro de la rueda: sin
  `apt` en la imagen.
- Ni el BlurHash ni la fijación de IP añaden código nativo ni paquetes.
- La degradación silenciosa por un sdist queda cerrada por construcción (§1.3).

### Negative / trade-offs
- Los parches de libwebp/libjpeg dependen de que Pillow publique versión. Entre el aviso y la versión
  hay una ventana en la que estamos expuestos (es el tercer disparador de [DA-7]).
- Pillow también llega a la imagen `worker`, aunque no lo use.
- Hay unas 80 líneas propias de BlurHash que mantener, y retienen el GIL unos milisegundos por imagen.
- La versión exacta de Pillow queda pendiente de una comprobación en la web (§1.4).

## Validation / revisit trigger
- Una versión mayor nueva de Pillow, o un cambio en lo que trae su rueda (por ejemplo, que deje de
  traer libwebp).
- Un aviso en libwebp, libjpeg-turbo, libpng o zlib **sin** versión de Pillow que lo corrija. Eso
  activa también [DA-7] (proceso `spawn`).
- Añadir un formato además de JPEG/PNG/WEBP a `formats=`.
- Los disparadores de [DA-7]: un host fuera de la CDN de Google, o la portada de playlist subida por el
  usuario (D-10).
- Cambiar la versión de Python o la base del Dockerfile (hay que revisar las ruedas), o una
  arquitectura nueva (arm64).
- httpx 1.0 (el tope del rango), o que httpcore deje de leer `sni_hostname`.
- Que el BlurHash propio pase de ~10 ms por hash, o que no coincida con los vectores de referencia
  (§2.3, plan B).
