# M4 — OWNER TEST PACKAGE

Fecha: 2026-09-26 · Probado por el owner el 2026-09-27 · `M4.status` = `COMPLETE` · `owner_approval` = **`APPROVED`** (2026-09-28)

> En su primera ronda el owner encontró un fallo real: cerrar otra sesión no
> revocaba nada y hacía desaparecer toda la lista. Corregido, verificado contra
> el servidor real y vuelto a probar por él. El detalle está en
> `docs/quality/milestones.md`, en la entrada de M4.

Mismo formato que M2 y M3, partido en dos: los casos de infraestructura los
ejecuto y te los reporto yo; tu parte es lo que solo tú puedes juzgar usando la
app.

---

## A. Summary

M4 es **la sesión que sobrevive**. Hasta ahora entrabas, y quince minutos
después tu credencial estaba muerta sin que nada la renovara — no se notaba
porque ningún endpoint la exigía todavía. Eso se acabó.

Lo que cambia para ti, en una frase por cosa:

- **Cierras la app y al volver sigues dentro**, sin escribir la contraseña. Eso
  es lo que hace la casilla *Remember this device*, que hasta hoy no hacía nada.
- **Una sesión de trabajo larga ya no se corta.** La app renueva su credencial
  por debajo, sin que lo veas y sin sacarte al login.
- **Ajustes → Account → Active sessions muestra tus sesiones reales**, no la
  lista inventada de M0, y cerrar una desde ahí la cierra de verdad en el
  servidor.
- **Sign out cierra la sesión en el servidor**, no solo en tu pantalla.

Y una cosa que no se ve pero es la razón de ser del milestone: la credencial
larga **rota en cada uso**. Cada vez que la app renueva, el valor anterior deja
de valer. Si alguien te robara uno y lo usara, el servidor detecta que se usó
dos veces y **mata toda la cadena de esa sesión**, la del ladrón y la tuya. Tú
vuelves al login; él se queda fuera igual.

Qué **no** entra, y no es un fallo: invitar a otros usuarios, roles y permisos,
el diario de auditoría, y desactivar cuentas desde la API. Eso es M5 y M24a.

**Seguirás viendo la app con datos de ejemplo.** El catálogo real es M6. Lo que
ya es real es tu usuario, tu sesión y tus dispositivos.

---

## B. Lo que he ejecutado yo (2026-09-26)

Contra el stack levantado y, donde se dice, contra tu base real.

| # | Qué comprueba | Resultado |
|---|---|---|
| 1 | Batería del servidor | **295 pruebas**, sin una sola omisión |
| 2 | Batería del cliente | **553 pruebas**, `flutter analyze` limpio |
| 3 | Cliente real contra servidor real | **11 pruebas en vivo**, en tres ficheros |
| 4 | **"Remember this device" de verdad** | Entra, guarda la credencial, y un arranque nuevo con esa credencial entra sin contraseña |
| 5 | Sin marcar la casilla | No se guarda nada: ni credencial ni identidad |
| 6 | Cerrar sesión | Borra las dos cosas del almacén |
| 7 | La lista de dispositivos tras entrar | Llega rellena, con la sesión actual marcada |
| 8 | El esquema de tu base real | Revisión `0004_sessions`, tu Owner intacto |
| 9 | Rotación bajo concurrencia, mismo token | Siempre **un solo** token activo, sesión nunca revocada |
| 10 | Rotación bajo concurrencia, **tokens distintos de la misma familia** | 20 de 20 correctas. Antes de la corrección, 20 de 20 **echaban al usuario** |
| 11 | Token de refresco mal formado | `401`. Antes, cualquiera provocaba un `500` sin autenticarse |
| 12 | Credencial mal formada en la cabecera | `401` en cualquier endpoint. Antes, `500` |
| 13 | Un token cerrado por caducado, presentado otra vez | `401` de caducado, **sin** matar la sesión |
| 14 | Intento de burlar la comprobación de rutas protegidas | 2 evasiones encontradas y cerradas; reintentadas y detectadas |
| 15 | El rol que descarga música | No puede **ni leer** la tabla de credenciales |
| 16 | El almacén seguro colgado | Se rinde a los 5 s y la app sigue viva en vez de congelarse |
| 17 | **La app de Windows compila** | `melora_client.exe` construido. Este caso **faltaba**, y por eso el primer intento de arrancar la app te falló: ver el aviso de abajo |

Los casos 10 a 16 salen de las tres revisiones de este milestone y de una
comprobación mía. Todos estaban rotos y todos están corregidos; los incluyo
para que conste que se verificaron, no solo que se arreglaron.

> **Se me escapó comprobar que la app compila, y lo pagaste tú.** M3 tenía ese
> caso; en M4 lo perdí justo en el milestone que **añade un plugin con código
> nativo**. Las 553 pruebas corren en la VM de Dart y no tocan el compilador de
> C++, así que pasaron con el plugin sin compilar. No es que la comprobación
> fallara: es que no existía. Ya está de vuelta, y el problema concreto de tu
> máquina está explicado en `MeloraClient/README.md`.

> **Tus pruebas en vivo dejaron huella en tu base.** Al verificar el ciclo
> completo inicié sesión de verdad varias veces, así que hay unas cuantas
> sesiones "Windows" mías en tu lista de dispositivos. No puedo borrarlas yo:
> no tengo permiso para escribir en tu base, y me parece bien que no lo tenga.
> La forma limpia de quitarlas es **hacer primero el TEST M4-F** (*Sign out of
> all*) y volver a entrar: tu propia prueba limpia el desorden. Si prefieres el
> atajo, el comando está en la sección D.

---

## C. Lo que tienes que probar tú

Seis casos. Los dos primeros son el corazón del milestone.

### Preparación

Con el stack levantado, desde `MeloraServer/`:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

Y la app, desde `MeloraClient/`:

```bash
flutter run -d windows
```

**Si eso falla con `Error: Build process failed.`**, es el asunto de la ATL de
Visual Studio: tu máquina tiene dos conjuntos de herramientas de MSVC y el que
la compilación elige por defecto no trae ATL, que el plugin del almacén seguro
necesita. `MeloraClient/README.md` lo explica entero, con cómo comprobarlo y
las dos formas de arreglarlo. El atajo para arrancar ahora mismo, sin instalar
nada, es forzar el otro conjunto en esa ventana de PowerShell:

```powershell
$env:VCToolsVersion = "14.44.35207"; flutter run -d windows
```

Conecta a `http://localhost:8000` como siempre.

### TEST M4-A — Cerrar la app y volver sin escribir la contraseña

**Pasos:**
1. En el login, **marca la casilla "Remember this device"** y entra con tu cuenta.
2. Cierra la app del todo (la ventana, no minimizarla).
3. Vuelve a abrirla.

**Lo que debe pasar:** la app entra sola. Verás la pantalla de arranque un
instante y después la app ya dentro, **sin pasar por el login**.

**Falla si:** te pide la contraseña, se queda en la pantalla de arranque, o
entra pero muestra un error.

### TEST M4-B — Lo mismo, pero sin marcar la casilla

**Pasos:** cierra sesión (Ajustes → Sign out), entra otra vez **sin marcar** la
casilla, cierra la app y vuelve a abrirla.

**Lo que debe pasar:** te pide la contraseña.

**Por qué:** sin marcar, la credencial vive solo en la memoria de la app y se
pierde al cerrarla. Es exactamente la diferencia que compra esa casilla, y
comprobar las dos mitades es lo que demuestra que no está puesta de adorno.

**Falla si:** entra sin pedirte nada — eso significaría que se guardó algo que
no debía guardarse.

### TEST M4-C — Dejarla abierta un buen rato

**Pasos:** entra, y deja la app abierta **más de veinte minutos** sin tocarla.
Después navega por ella: cambia de pantalla, entra en Ajustes.

**Lo que debe pasar:** todo sigue funcionando con normalidad.

**Por qué veinte:** la credencial corta dura quince minutos. Pasado ese rato, la
primera cosa que hagas obliga a la app a renovar por debajo. Si el mecanismo
estuviera mal, es justo ahí donde te escupiría al login.

**Falla si:** te saca al login, o la primera acción después del rato da error.

### TEST M4-D — Ver y cerrar tus sesiones

**Pasos:** Ajustes → Account → **Active sessions**.

**Lo que debe pasar:** ves tu sesión actual, con su nombre de dispositivo y
cuándo se usó por última vez. Ya no es la lista de ejemplo de antes.

**Para ver más de una** necesitas una segunda sesión. Dímelo y **te abro una
desde el servidor** mientras miras: debe aparecer una segunda fila. Tócala para
cerrarla y compruebo por mi lado que quedó revocada de verdad.

**Si ves muchas filas "Windows"**, son mías: las dejaron mis pruebas en vivo
(sección B). No es un fallo. Haz el TEST M4-F y vuelve a entrar para quedarte
solo con la tuya.

**Falla si:** la lista sale vacía, sigue mostrando dispositivos de la época de
los datos de ejemplo, o cerrar una fila no la quita.

### TEST M4-E — Sign out, y que signifique algo

**Pasos:** Ajustes → **Sign out**. Después cierra la app y vuelve a abrirla.

**Lo que debe pasar:** vuelves al login, y al reabrir la app **te pide la
contraseña** aunque antes hubieras marcado la casilla.

**Por qué importa la segunda parte:** cerrar sesión tiene que borrar la
credencial guardada. Si al reabrir entrase sola, el *Sign out* sería un botón
decorativo.

**Falla si:** al reabrir entra sin pedirte nada.

### TEST M4-F — Sign out of all

**Pasos:** entra, y ve a Ajustes → Account → **Sign out of all**.

**Lo que debe pasar:** te saca al login. Y si tenías otra sesión abierta, esa
también muere.

**Falla si:** te deja dentro, o la otra sesión sigue viva.

---

## D. Qué hacer si algo se queda a medias

Si la app se queda dentro pero falla en todo, o al revés, lo más rápido es salir
y volver a entrar: Ajustes → Sign out, y entrar de nuevo.

Si eso no basta, se pueden cerrar todas las sesiones desde el servidor. Desde
`MeloraServer/`:

```bash
docker compose exec postgres psql -U postgres -d melora -c "update session set revoked_at = now(), revoke_reason = 'user_revoked_all' where revoked_at is null"
```

Con eso, la próxima vez que abras la app te pedirá la contraseña. No toca tu
usuario ni tu contraseña: solo las sesiones.

---

## E. Critical Regression

**MeloraServer:** M1, M2 y M3 siguen intactos — arranque, migraciones bajo
bloqueo, los tres roles de PostgreSQL, handshake, modelo de error, límite de
intentos y login. El login cambia de forma **aditiva**: devuelve lo mismo que
antes y además la credencial larga.

**MeloraClient:** las pantallas aprobadas **no se rediseñan**. Cambia lo que
hacen por dentro el botón Sign out, la lista de Active sessions, Sign out of
all, la cifra de dispositivos y la casilla del login. La pantalla de conexión de
M2 y la de login de M3 se ven igual que ayer.

Se retiró el andamiaje que fingía las sesiones dentro de la app
(`mock_users.currentUserSessions` y los tres métodos que solo editaban una lista
en memoria). Sigue vivo, y conviene decirlo: los permisos de demostración (M5) y
el panel *M0 demo states*.

---

## F. Logs / Diagnostics

| Qué | Dónde |
|---|---|
| Arranque, renovaciones y revocaciones | `docker compose logs api` |
| Tus sesiones y su estado | `docker compose exec postgres psql -U postgres -d melora -c "select id, device_name, created_at, revoked_at, revoke_reason from session order by created_at desc"` |
| Qué envía la app | la consola de `flutter run` |

Ningún log contiene tu contraseña ni ninguna de las dos credenciales. La base
guarda **el SHA-256** de los tokens, no los tokens: quien lea tu base de datos
no puede suplantarte con lo que hay ahí.

---

## G. Known Issues

De la especificación §10, lo que te afecta como usuario:

1. **No se te dice por qué se cerró tu sesión** si el servidor la mató por
   sospecha de robo: ves el aviso genérico de sesión terminada. No hay elemento
   de interfaz aprobado para contarlo mejor.
2. **La lista de dispositivos solo está en móvil.** El escritorio muestra el
   recuento, que es lo que tiene el diseño aprobado.
3. **No se puede "cerrar las demás" desde la app**, solo esta o todas. El
   servidor sabe hacerlo; la interfaz aprobada no tiene el control.
4. **"Hace N minutos" puede ir hasta un minuto por detrás**: la marca de último
   uso se escribe con estrangulamiento para no castigar la base en cada
   petición.
5. **El nombre del dispositivo es lo que diga la app.** Dos móviles iguales se
   ven iguales y no se pueden renombrar.
6. **La primera petición tras quince minutos parada paga un viaje extra**, el de
   renovar. No hay renovación anticipada.
7. **No se puede cambiar de idea sobre "Remember this device"** sin cerrar
   sesión y volver a entrar.
8. **Desactivar una cuenta todavía no tiene quién lo dispare** desde la API: la
   validación ya lo comprueba y la revocación en cascada está escrita y probada,
   pero el botón es de M24a.
9. **Sigues siendo el único usuario**, así que el aislamiento entre usuarios no
   se puede probar de verdad hasta que haya invitaciones.
10. **En algún escritorio Linux puede no haber almacén seguro del sistema.** Ahí
    la app **no recuerda y te lo dice**, en vez de guardar la credencial en un
    sitio peor. No te afecta en Windows.

---

## H. Approval Request

M4 está listo para tu validación: seis casos, todos en la app.

No avanzaré a M5 hasta que respondas **APROBADO**.
