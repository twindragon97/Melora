# M3 — OWNER TEST PACKAGE

Fecha: 2026-09-25 · `M3.status` = `READY_FOR_OWNER_TEST` · `owner_approval` = `PENDING`

Formato de `docs/implementation-plan.md` §9 y §10, partido en dos como en M2:
los casos de infraestructura los ejecuto y te los reporto yo; tu parte es lo
que solo tú puedes juzgar usando la app.

---

## A. Summary

M3 es **el login**. Y con él llegan tres cosas que el proyecto no tenía:

- **La primera credencial persistente.** Tu contraseña vive en la base de datos
  cifrada con Argon2id, el algoritmo que ganó la competición de hashing de
  contraseñas, configurado para costar 64 MiB de memoria por intento. Eso es lo
  que hace caro probar contraseñas a lo bruto.
- **Las primeras tablas reales del producto**: `app_user` y `session`. Hasta
  ahora la base solo guardaba su propio registro de migraciones.
- **Tu cuenta de Owner**, creada al arrancar a partir del fichero de
  configuración del servidor. Si ya existe, el servidor **ignora** esas
  variables y lo registra: cambiar el fichero no altera tu contraseña.

Qué **no** entra, y no es un fallo: cerrar sesión, "recordar este dispositivo",
renovar la sesión cuando caduca, la lista de dispositivos, invitaciones, otros
usuarios, permisos y roles. Eso es M4 y M5.

**La sesión dura 15 minutos y nada la renueva todavía.** Tampoco hay ningún
sitio que exija el token, así que en M3 no vas a notar que caduca.

**Al entrar seguirás viendo la app con datos de ejemplo.** Es lo que decidiste
el 2026-09-25 y **no es una regresión**: el catálogo real llega en M6, y cada
pantalla se conectará en su milestone. Lo que ya es real es tu usuario y tu
sesión.

---

## B. Lo que he ejecutado yo (2026-09-25)

Contra el stack levantado, con tu Owner real en la base.

| # | Qué comprueba | Resultado |
|---|---|---|
| 1 | Tu Owner existe y con qué se guardó | 1 fila, `role=owner`, `status=active`, hash `$argon2id$v=19$m=65536,t=3,p=1` — nada en claro |
| 2 | El esquema está al día | Revisión `0003_single_owner`, tablas `app_user` y `session` |
| 3 | La migración nueva sobre tu base ya poblada | Aplicada sin error; tu Owner **no** se recreó |
| 4 | Arranque con un Owner ya existente | Ignora las variables del fichero y lo registra en el log |
| 5 | Arranque sin Owner y sin variables | **Se niega a servir**: no abre el puerto en vez de arrancar a medias |
| 6 | Login correcto | `200`, token, `expires_in: 900`, y **ningún token de refresco** (eso es M4) |
| 7 | Lo que guarda la base del token | El **SHA-256** del token, no el token. Quien lea tu base no puede suplantarte |
| 8 | Contraseña incorrecta | `401 auth.invalid_credentials` |
| 9 | Usuario inexistente | Respuesta **byte a byte idéntica** a la anterior |
| 10 | **Cuenta desactivada con la contraseña correcta** | La **misma** respuesta. Ni acertando se distingue |
| 11 | Tiempo de respuesta, servidor recién reiniciado | 123 ms frente a 131 ms. Antes había 74,5 ms de diferencia y delataba si una cuenta existía |
| 12 | Límite de intentos | Corta en el **sexto** intento del minuto, con `code: rate_limited` |
| 13 | Cliente demasiado antiguo contra el login | `426`, con la versión mínima en el cuerpo |
| 14 | Memoria bajo ráfaga de logins | En reposo 67 MiB, pico 132 MiB, vuelve a 67. **Nadie puede dejarte sin memoria** |
| 15 | Batería del servidor | **203 pruebas**, en los dos órdenes, sin omisiones |
| 16 | Batería del cliente | **499 pruebas**, `flutter analyze` limpio |
| 17 | Cliente real contra servidor real | **7 pruebas en vivo**, 4 de ellas iniciando sesión de verdad |
| 18 | La app de Windows compila | `melora_client.exe` construido sin error |

Los casos 10, 11 y 14 salen de los hallazgos de las revisiones de este
milestone, ya corregidos; los incluyo para que conste que se verificaron contra
el servidor real.

---

## C. Lo que tienes que probar tú

Cuatro cosas, todas en la app.

### Preparación

Con el servidor levantado, desde `MeloraServer/`:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

Y la app, desde `MeloraClient/`:

```bash
flutter run -d windows
```

Conecta primero a `http://localhost:8000`, como en M2.

### TEST M3-A — Entrar con tu cuenta

**Pasos:** en la pantalla de login, tu usuario y tu contraseña del `.env`.

**Lo que debe pasar:** entras, y la app se abre en su pantalla principal.

**Falla si:** te rechaza con las credenciales buenas, se queda colgada, o el
botón deja de responder.

### TEST M3-B — Fallar a propósito

**Pasos:** vuelve a la pantalla de login y prueba dos cosas, por separado:
1. Tu usuario con una contraseña equivocada.
2. Un usuario que no existe, con cualquier contraseña.

**Lo que debe pasar:** el **mismo** mensaje en los dos casos, el campo de la
contraseña se vacía, el usuario se conserva y puedes reintentar.

**Por qué el mismo mensaje:** si dijera "ese usuario no existe" en un caso y
"contraseña incorrecta" en el otro, cualquiera podría averiguar qué cuentas hay
en tu servidor probando nombres. Que sea idéntico es deliberado.

**Falla si:** los dos mensajes son distintos, o si la app se queda bloqueada.

### TEST M3-C — Insistir demasiado

**Pasos:** falla el login seis veces seguidas, rápido.

**Lo que debe pasar:** a partir del sexto intento en el mismo minuto, el
servidor deja de atender y la app te lo dice. Esperando un minuto vuelve a
funcionar.

**Falla si:** puedes seguir intentándolo sin límite.

### TEST M3-D — Mirar la app por dentro

**Pasos:** una vez dentro, date una vuelta por las pantallas.

**Lo que debe pasar:** ves el contenido de ejemplo de siempre. **Eso es lo
correcto**, no un fallo: el catálogo real llega en M6.

---

## D. Si pierdes la contraseña del Owner

En M3 **no hay ninguna forma de recuperarla**: no hay correo, no hay otro
administrador que pueda restablecerla, y el procedimiento de emergencia es de
M5b. Lo aprobaste así el 2026-09-25 a cambio de dejar la salida documentada.

La salida es **borrar** la fila y dejar que el servidor la vuelva a crear:

```bash
cd C:/Users/Joel/Documents/Melora/MeloraServer
docker compose exec postgres psql -U postgres -d melora -c "delete from app_user where role='owner'"
```

Después, pon la contraseña nueva en `MELORA_OWNER_PASSWORD` dentro de `.env` y
recrea el contenedor:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --force-recreate api
```

**Borrar, nunca desactivar.** Si en vez de borrarla la desactivas y reutilizas
el mismo nombre de usuario, el arranque falla y el servidor se queda sin servir.
Lo encontró la auditoría de este milestone y por eso está escrito aquí.

Y ojo con la contraseña nueva: desde este milestone **se rechazan las que
contienen el nombre del producto o de tu instancia**. `melora2077` ya no valdría
para crear un Owner (tu Owner actual no se ve afectado, porque ya existe).

---

## E. Critical Regression

**MeloraServer:** M1 y M2 siguen intactos — arranque, migraciones bajo bloqueo,
reparto de los tres roles de PostgreSQL, handshake, modelo de error y límites.
Sus pruebas siguen dentro de las 203.

**MeloraClient:** la única pantalla que cambia de comportamiento es la de login.
La de conexión de M2 sigue igual. El resto de la app sigue con datos simulados.
Se retiró el andamiaje que comparaba credenciales **dentro** de la app, que es
lo que había en M0.

---

## F. Logs / Diagnostics

| Qué | Dónde |
|---|---|
| Arranque, creación del Owner y errores | `docker compose logs api` |
| Intentos de login | `docker compose logs api` |
| Tu usuario y tu sesión | `docker compose exec postgres psql -U postgres -d melora` |
| Qué envía la app | la consola de `flutter run` |

Ningún log contiene tu contraseña: está comprobado en los tres caminos del
arranque y en el login. Si algo falla, el cuerpo del error trae un `request_id`
que lo cruza con el log.

---

## G. Known Issues

1. **La sesión dura 15 minutos y nada la renueva.** No se nota en M3 porque
   ningún endpoint exige el token todavía. M4 lo resuelve.
2. **Desactivar una cuenta no invalida su sesión.** Sin efecto en M3, por lo
   mismo; anotado para que M4 compruebe el estado de la cuenta y no solo la
   caducidad.
3. **Los logins se serializan de dos en dos.** Medido: cinco simultáneos tardan
   930 ms en total. Es inherente a Argon2id en un servidor doméstico; un
   atacante puede hacerte esperar, no tumbarte.
4. **El contador del límite vive en la memoria del proceso** y no interpreta
   `X-Forwarded-For`, igual que en M2.
5. **Una instancia arrancada en M3 nunca tendrá el registro de auditoría de la
   creación de su Owner.** El diario de auditoría es de M5b y esas entradas no
   se pueden rellenar hacia atrás.
6. **Solo hay un usuario en la instancia**, así que el aislamiento entre
   usuarios no se puede probar hasta que existan invitaciones.

---

## H. Approval Request

M3 está listo para tu validación: cuatro casos, todos en la app.

No avanzaré a M4 —sesiones, renovación, "recordar este dispositivo" y cerrar
sesión— hasta que respondas **APROBADO**.
