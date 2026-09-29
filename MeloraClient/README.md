# MeloraClient

Flutter client location.

Do not scaffold/implement until Phase 0 Discovery has been completed and approved. Phase 1 is a navigable prop/mock application based on:

- `../Melora UI-UX Design/Melora App.dc.html` (mobile)
- `../Melora UI-UX Design/Melora App Desktop.dc.html` (desktop)

## Compilar para Windows: ATL y el conjunto de herramientas de MSVC

Desde **M4**, el cliente depende de `flutter_secure_storage` (ADR-0017), que en
Windows trae un plugin en C++ que incluye `<atlstr.h>` — la **ATL** de Visual
Studio. Si falta, `flutter run -d windows` termina con un escueto:

```
Error: Build process failed.
```

y solo el modo verboso (`-v`) enseña la causa real:

```
flutter_secure_storage_windows_plugin.cpp(6,10):
fatal error C1083: cannot open include file: 'atlstr.h'
```

**El caso confuso, y el que se dio en esta máquina (2026-09-27): ATL instalada
y el error igual.** Visual Studio puede tener varios conjuntos de herramientas
MSVC a la vez, y ATL se instala **por conjunto**. Aquí había dos:

| Conjunto | ATL |
|---|---|
| `14.44.35207` | sí |
| `14.36.32532` | **no** |

Y `VC/Auxiliary/Build/Microsoft.VCToolsVersion.v143.default.txt` decía
`14.36.32532`, que es el fichero que MSBuild lee al compilar con el conjunto
`v143`. Es decir: ATL estaba instalada, pero para el conjunto que la
compilación **no** elegía. El fichero hermano
`Microsoft.VCToolsVersion.default.txt` decía `14.44.35207`, lo que hace el
diagnóstico especialmente engañoso.

El conjunto antiguo queda fijado como predeterminado de `v143` por tener
instalado el componente `Microsoft.VisualStudio.Component.VC.14.36.17.6.x86.x64`.

### Cómo comprobarlo

```bash
cat "/c/Program Files/Microsoft Visual Studio/2022/Community/VC/Auxiliary/Build/Microsoft.VCToolsVersion.v143.default.txt"
```

Ese número es el conjunto que se va a usar. Comprueba si tiene ATL:

```bash
ls "/c/Program Files/Microsoft Visual Studio/2022/Community/VC/Tools/MSVC/<ese-número>/atlmfc/include/atlstr.h"
```

### Cómo arreglarlo

**Permanente, en el Instalador de Visual Studio → Modificar → Componentes
individuales.** Cualquiera de las dos:

- **Añadir** la ATL del conjunto fijado (busca `ATL` y marca la entrada cuya
  versión coincida con la del fichero `v143.default.txt`), o
- **Quitar** el conjunto antiguo `MSVC v143 - VS 2022 C++ x64/x86 build tools
  (v14.36)` si ningún otro proyecto lo necesita: entonces `v143` pasa a
  resolverse al conjunto actual, que ya tiene ATL.

**Inmediato, sin instalar nada**, forzando el conjunto para una ejecución
(PowerShell):

```powershell
$env:VCToolsVersion = "14.44.35207"; flutter run -d windows
```

Sustituye el número por el conjunto que sí tenga `atlmfc`. Es un apaño por
sesión de terminal: no sobrevive a una ventana nueva, y por eso no es la
solución.

### Por qué esto no lo cazó la batería de pruebas

No puede. `flutter test` corre en la VM de Dart y no invoca el compilador de
C++, así que las 553 pruebas y `flutter analyze` pasan con el plugin nativo sin
compilar. **Compilar la app de escritorio es una comprobación aparte**, y tiene
que ejecutarse cada vez que se añade o se actualiza un plugin con código
nativo:

```bash
flutter build windows --debug
```

### Pruebas en vivo del catálogo (M6)

`test_live/catalog_live_test.dart` necesita un servidor **con catálogo
sembrado**, y la semilla solo corre en un entorno declarado `development`
(M6 §5.1). Para no tocar la instancia real ni su `.env`, se levanta una
segunda API contra la base de pruebas, con las variables pasadas en la propia
línea de comandos:

```sh
cd MeloraServer
MELORA_DB_NAME=melora_ci MELORA_ENVIRONMENT=development MELORA_API_PORT=8100 \
  MELORA_OWNER_USERNAME=<owner-de-prueba> MELORA_OWNER_PASSWORD=<contraseña-de-prueba> \
  ./.venv/Scripts/python.exe -m melora.entrypoints.cli api
```

`MELORA_OWNER_PASSWORD` hace falta porque una base vacía no tiene Owner y el
arranque lo crea; tiene que cumplir la política (entre otras cosas, **no puede
contener `melora`**, así que la contraseña de la instancia real no sirve aquí).

Con eso en marcha, se siembra y se crea la cuenta de oyente contra esa misma
base, y después:

```sh
cd MeloraClient
flutter test test_live/catalog_live_test.dart \
  --dart-define=MELORA_LIVE_SERVER_URL=http://localhost:8100 \
  --dart-define=MELORA_LIVE_LISTENER_USERNAME=<oyente> \
  --dart-define=MELORA_LIVE_LISTENER_PASSWORD=<contraseña>
```

Un fichero por ejecución: el servidor corta en el sexto login por minuto.

**Trampa que costó un falso rojo (2026-09-29).** Arrancar una API contra
`melora_ci` **crea un Owner** en esa base, porque el arranque bootstrapea el
Owner único si no hay ninguno. Y `tests/integration/test_identity_schema.py`
comprueba justamente que **solo puede existir un Owner**: con el Owner de las
pruebas en vivo dentro, cinco de sus casos fallan en la siguiente ejecución de
la batería... y esos mismos casos lo borran como efecto colateral, así que a la
tercera vuelve a estar verde. Un fallo que desaparece al repetir es peor que uno
que se queda.

Después de una sesión de pruebas en vivo, hay que dejar la base como estaba:



y borrar las cuentas creadas para la ocasión. Lo correcto a medio plazo es una
base aparte para las pruebas en vivo, en vez de compartir la de integración;
mientras no exista, esta nota es la guarda.
