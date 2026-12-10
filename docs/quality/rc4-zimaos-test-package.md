# v1.0.0-rc.4 · Paquete de prueba: compose importable en ZimaOS

Decisiones: D-458 y ADR-0053. Estado que se entrega: el commit que se etiquete como `v1.0.0-rc.4` (se publica sólo con
tu aprobación).

## Lo que cambia para ti

- **El compose está en la raíz del repositorio** (`docker-compose.yml`), es corto y se importa en ZimaOS **tal cual**:
  sin variables `${...}`, sin marcadores `<...>`, sin scripts dentro y con la versión fija (nunca `latest`).
- **La release sólo adjunta los clientes** (APK, instalador de Windows y AppImage) más el código fuente que pone GitHub.
- **Pistas y copias en `/DATA/AppData/melora/media` y `/DATA/AppData/melora/backups`**, visibles desde Archivos.
- **Red propia**: la base de datos sólo es alcanzable desde los contenedores de Melora.
- **Carpetas nuevas**: si Docker crea la carpeta vacía como root, Melora la toma al arrancar (sólo la raíz vacía; nunca
  una carpeta con contenido).

## Lo que ya he medido yo

| qué | resultado |
|---|---|
| Pruebas de A a G en tu ZimaOS | importa, edita y guarda; `networks:` respetada; carpetas `/DATA` escribibles |
| Unidad y arquitectura del servidor | 10097 pasadas, 37 saltadas |
| e2e con el compose de la raíz (Docker) | 52 pasadas, sin restos |
| Aislamiento de la red | un contenedor fuera de `melora-net` no alcanza la base; dentro, sí |
| Carpetas que no existen | Docker las crea de root, Melora las toma y arranca sana |
| Revisión y auditoría (tres vueltas) | PASS; lo encontrado, arreglado |

Pendiente de medir en GitHub al publicar: el ensayo de la release en Linux (lo lanzo yo antes del tag).

## Tu parte (en ZimaOS)

Antes: desinstala las apps de prueba «Melora prueba A…G» si siguen ahí.

1. **Importar.** Descarga el compose del tag:
   `https://raw.githubusercontent.com/twindragon97/Melora/v1.0.0-rc.4/docker-compose.yml`
   y en ZimaOS: Instalar app personalizada → Importar → pega o sube el fichero.
   - **Esperado:** ningún aviso de marcadores ni puertos raros; el formulario muestra los servicios `api`, `worker` y
     `postgres`.
2. **Owner.** En el servicio `api`, rellena `MELORA_OWNER_USERNAME`, `MELORA_OWNER_EMAIL` y
   `MELORA_OWNER_PASSWORD`. No cambies las carpetas.
   - **Esperado:** se guarda e instala sin error.
3. **Primer arranque.** Espera hasta 5 minutos (la base tarda ~1 minuto en crearse en tu equipo).
   - **Esperado:** los tres contenedores en marcha; `http://IP-DEL-ZIMA:8000/healthz` responde.
4. **Clientes.** Conecta el móvil o el escritorio a `http://IP-DEL-ZIMA:8000` y entra con el Owner.
5. **Descarga.** Busca y descarga una pista (por ejemplo «Back In Black»).
   - **Esperado:** se reproduce, y en Archivos aparece en `/DATA/AppData/melora/media`. *(Es el primero de los dos
     fallos que originaron M26.)*
6. **Copia.** En Administración, haz una copia de seguridad.
   - **Esperado:** aparece en `/DATA/AppData/melora/backups`.
7. **Editar y guardar.** En ZimaOS, edita la app y pon `MELORA_PUBLIC_URL` en `api` **y** en `worker` con comillas,
   tal como lo escribiste la otra vez: `"http://IP-DEL-ZIMA:8000"`. Guarda.
   - **Esperado:** guarda sin error, se recrea y la app sigue funcionando; un enlace de invitación nuevo usa esa
     dirección. *(Es el segundo fallo que originó M26.)*
8. **Release.** En la página de la release `v1.0.0-rc.4` de GitHub.
   - **Esperado:** como adjuntos, sólo los tres clientes y el código fuente.

Si algo falla, cópiame el mensaje o el registro del contenedor (Registros en ZimaOS) y en qué paso.

## Si todo va bien

Dime **APROBADO** y publico la `v1.0.0` estable (con `latest`).
