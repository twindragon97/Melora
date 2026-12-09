# M26 · Paquete de prueba: endurecimiento y release

Base del milestone: `752150a1`. Estado que se entrega: `8ffa6ab2`, **subido a `main`** con tu aprobación del
2026-12-09.

## Lo que M26 es

M26 es casi todo **por dentro**: despliegue, seguridad y la release. Para ti, en el día a día, **la app debería
comportarse exactamente igual que antes**. Eso es lo primero que te pido comprobar.

Lo que sí ves:

- **Licencias de libmpv y FFmpeg** en la página de licencias del cliente de Windows, con sus textos completos.
- **Dos avisos nuevos en Administración**, que sólo aparecen en situaciones raras (los explico abajo).

Lo que no ves pero cambia:

- Los contenedores corren **sin privilegios** (usuario 999 en desarrollo, sin capacidades, `no-new-privileges`).
- El compose de despliegue **genera solo las contraseñas de la base**: en un `.env` publicado sólo va el Owner.
- Una configuración inválida se nombra **antes de migrar**, sin trazas y sin repetir el valor.
- Proxy de confianza e IP real (`MELORA_TRUSTED_PROXIES`), plazo en el tiempo real, métricas en puerto aparte y
  apagadas, y restauración en una máquina nueva con `restore --key-file`.
- Los dos fallos que encontraste en ZimaOS (carpeta de medios del anfitrión y `MELORA_PUBLIC_URL` con comillas)
  ahora dan un mensaje claro que dice qué hacer.

## Lo que ya he medido yo

| qué | resultado |
|---|---|
| Unidad y arquitectura del servidor | 10075 pasadas, 37 saltadas |
| Integración del servidor (sola, en `melora_ci`) | 3412 pasadas, 1 saltada |
| Cliente (`flutter analyze` + `flutter test`) | sin avisos · 5678 pasadas |
| e2e con el compose de la release (Docker, Linux) | 42 pasadas, sin restos |
| Ensayo de la release en GitHub (sin publicar) | los seis jobs en verde: e2e, APK, AppImage, instalador de Windows, imágenes |
| **Descarga real** con las imágenes nuevas | «Back In Black» de AC/DC, disponible en ~11 s, audio servido |
| **Tu actualización, ensayada en una copia desechable** | reconstruir + `up -d` basta: datos, login, llavero y propietarios conservados; api y worker sanos, sin reinicios |
| Revisión y auditoría de todo el milestone | PASS; lo bajo que no se arregló está anotado en `improvements.md` §120-§123 |

## Tu parte

### 1. Actualiza tu stack de desarrollo

Desde la carpeta del servidor. Postgres también se recrea (cambian sus permisos de contenedor), así que hay un corte
de unos segundos. **No hace falta `down` ni tocar el `.env`.**

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer
```

```powershell
docker compose build api worker
```

```powershell
docker compose up -d
```

Cuando acabe, `docker compose ps` debe mostrar `api` **healthy** y `worker` **running** (no `restarting`).

### 2. Instala el cliente nuevo

Los clientes de este estado ya están construidos y firmados en el ensayo de la release: abre
<https://github.com/twindragon97/Melora/actions/runs/48327847287>, baja al apartado **Artifacts** y descarga
`melora-windows` (instalador) y `melora-android` (APK). Si prefieres que te los instale yo como otras veces, dímelo.

### 3. Comprueba que todo sigue igual

Es la prueba importante, porque es lo que el endurecimiento podría haber roto:

1. **Entra** con tu usuario de siempre, en móvil y escritorio.
2. **Reproduce** algo que ya tuvieras descargado.
3. **Descarga una canción nueva** desde la búsqueda y espera a que pase a disponible. Esto ejercita el worker sin
   privilegios y el actualizador de yt-dlp.
4. **Recorre tus pantallas de siempre**: inicio, búsqueda, artista, álbum, listas, biblioteca, cola, descargas.
5. **Administración**: cola de descargas, usuarios y copias de seguridad. Lanza una copia si quieres: debe acabar
   bien, como antes.

Si algo de esto se comporta distinto que antes de M26, es un defecto: dime qué y dónde.

### 4. Mira las licencias (Windows)

En el cliente de **Windows**: **Ajustes → Ayuda y acerca de → Licencias de código abierto** (en inglés, *Help and
about → Open source licenses*). Deben aparecer **libmpv** y **FFmpeg**, y al abrirlas, su aviso seguido de los textos
completos (LGPL-2.1 para libmpv; LGPL-3.0 y GPL-3.0 para FFmpeg). En Android no salen, y es correcto: allí la
reproducción usa otro motor que no las lleva.

## Lo que no te pido probar, y por qué

- **Los dos avisos nuevos de Administración**: el de *carpeta de copias sin escritura* sólo sale si el volumen de
  copias no admite escritura, y el de *frescura no probada* sólo tras restaurar en una instancia nueva. Provocarlos
  exige romper tu instalación; los cubren pruebas de integración y e2e.
- **ZimaOS**: para probar allí los dos arreglos hacen falta las imágenes **publicadas**, y eso sólo pasa al crear
  una versión (un tag). Cuando quieras publicar, lo preparo y lo pruebas allí.
- **Proxy, IP real, métricas, restauración en otra máquina**: no tienen nada visible en tu uso normal; están medidos
  en e2e.

## Si das el APROBADO

M26 queda cerrado. Lo siguiente sería **publicar la versión** (un tag dispara la release real: imágenes en `ghcr.io`
y clientes en GitHub Releases), y probar en ZimaOS los dos fallos originales con esas imágenes.
