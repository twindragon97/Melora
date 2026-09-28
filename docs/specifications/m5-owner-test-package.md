# M5 — OWNER TEST PACKAGE

Fecha: 2026-09-28 · `M5.status` = `COMPLETE` · `owner_approval` = **`APPROVED`** (2026-09-28)

> El owner ejecutó los casos A, B, D y E. El C no pudo ejecutarlo —a un
> oyente no se le muestra el acceso, que es el comportamiento correcto— y
> quedó cubierto con pruebas de interfaz. El caso E estaba **mal escrito
> por mí** y él lo detectó: ver `docs/quality/milestones.md`, entrada de M5.

Mismo formato que M2, M3 y M4, partido en dos: los casos de infraestructura los
ejecuto y te los reporto yo; tu parte es lo que solo tú puedes juzgar usando la
app.

---

## A. Summary

M5 es **la primera vez que el servidor dice "esto tú no puedes hacerlo"**.

Hasta ahora tu servidor sabía quién eras y no sabía qué podías hacer. Peor: la
app **se lo inventaba**. Cualquiera que iniciara sesión se convertía en Owner
dentro del programa, porque el cliente copiaba un usuario de ejemplo con todos
los permisos y le cambiaba el nombre. Con una sola cuenta daba igual. Desde hoy
hay dos.

Lo que cambia para ti:

- **Tu app pregunta al servidor quién eres** nada más entrar, y pinta lo que ese
  usuario puede hacer, ni más ni menos.
- **Hay una segunda cuenta**, `marta`, de tipo *oyente*. Sirve para comprobar lo
  único que de verdad demuestra que la autorización funciona: que alguien vea
  **menos** que tú.
- **La pantalla de conexión arranca con la dirección de tu servidor escrita.** No
  vuelves a teclearla.
- **Una sola sesión por aparato.** Entrar otra vez desde el mismo dispositivo
  cierra la anterior, en vez de acumular filas en tu lista de dispositivos.

Qué **no** entra, y no es un fallo: crear, invitar, desactivar o cambiarle el rol
a alguien desde la app. Eso es M24a. M5 construye el mecanismo de permisos; las
pantallas que lo usan llegan después. Las cuatro secciones de administración
siguen vacías de contenido real.

**Sigues viendo la app con datos de ejemplo.** El catálogo es M6.

---

## B. Lo que he ejecutado yo (2026-09-28)

Contra el stack levantado y, donde se dice, contra tu instancia real.

| # | Qué comprueba | Resultado |
|---|---|---|
| 1 | Batería del servidor | **364 pruebas**, sin una sola omisión |
| 2 | Batería del cliente | **567 pruebas**, `flutter analyze` limpio |
| 3 | Cliente real contra servidor real | **15 pruebas en vivo**, en cinco ficheros |
| 4 | **Tu cuenta contra tu servidor** | 25 permisos, rol `owner` |
| 5 | **La cuenta de oyente contra tu servidor** | 7 permisos y **ninguno de administración**, comprobados uno a uno |
| 6 | La app con una cuenta de oyente | No recibe ni un permiso administrativo por el camino real, no por un doble |
| 7 | Dos arranques del mismo aparato | La sesión anterior queda cerrada con motivo `superseded_by_same_device` |
| 8 | Dos usuarios en el mismo aparato | **No se expulsan**: comprobado que la prueba falla si se quita el usuario de la condición |
| 9 | Identificador de aparato vacío o larguísimo | Se ignora y se entra igual; no bloquea el login |
| 10 | La cuenta creada por consola | **Puede iniciar sesión de verdad**: sin eso, el comando produciría usuarios que no entran |
| 11 | Un segundo Owner por consola | Rechazado por tres vías distintas |
| 12 | La contraseña en el alta | No aparece en la línea de comandos, ni en el log, ni en ningún mensaje de error |
| 13 | Lo que devuelve `/me/bootstrap` | Ni hash, ni tokens, ni datos de nadie más; seis campos y ninguno de sobra |
| 14 | Pedir el bootstrap de otra persona | **Imposible**: el endpoint no acepta ningún identificador |
| 15 | Una concesión que intenta dar permisos de Owner | Ignorada |
| 16 | Dos rutas en el mismo camino | Violación detectada por las tres comprobaciones de arquitectura |
| 17 | Burlar la comprobación de permisos | Cinco intentos, incluido falsificar la procedencia; todos detectados |
| 18 | El rol que descarga música | No puede ni leer la tabla de permisos |
| 19 | Tu base real tras la migración | Revisión `0005`, tu Owner intacto |
| 20 | **La pantalla restringida** (tu TEST M5-C) | Un oyente ve la pantalla de acceso denegado en las cuatro secciones, sin que el texto nombre lo que hay detrás; el Owner entra. Comprobado que fallan si se rompe el control |

Los casos 15 a 17 salen de las revisiones de este milestone y estaban rotos:
se incluyen para que conste que se verificaron después de corregirlos, no solo
que se arreglaron.

> **Dos revisiones encontraron cinco cosas serias, y una la había dejado yo a
> medias.** La más grave: se podían registrar dos rutas en el mismo camino y
> las **tres** comprobaciones de arquitectura daban verde mientras la que de
> verdad respondía no comprobaba ningún permiso. Es la sexta vez en este
> proyecto que una de esas comprobaciones aprueba estando ciega. Todas
> corregidas, con su prueba, antes de pasarte esto.

---

## C. Lo que tienes que probar tú

Cinco casos. El segundo es el milestone entero.

### Preparación

Con el stack levantado, desde `MeloraServer/`:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

Y la app, desde `MeloraClient/`:

```bash
$env:VCToolsVersion = "14.44.35207"; flutter run -d windows
```

(Lo del `VCToolsVersion` es el asunto de la ATL de Visual Studio que ya conoces;
está explicado en `MeloraClient/README.md`. Si ya lo arreglaste de forma
permanente en el instalador, basta con `flutter run -d windows`.)

**La segunda cuenta ya existe en tu servidor:**

| Usuario | Contraseña | Rol |
|---|---|---|
| `joel` | la tuya | Owner |
| `marta` | `bicicleta-verde-77` | Oyente |

`marta` es una cuenta de prueba que creé con el comando del servidor. Cuando
apruebes M5, bórrala o cámbiale la contraseña.

### Un paso previo que hace falta: limpiar las sesiones viejas

Tu instancia arrastra **cuatro sesiones vivas sin identificador de aparato**:
son de antes de que D-96 existiera y de mis comprobaciones contra el servidor.
Si las dejas, el TEST M5-D contaría filas que no son tuyas y no probaría nada.

Lo más limpio es que lo hagas desde la app: entra con tu cuenta y usa
**Ajustes → Account → Sign out of all**. Eso las cierra todas, incluida la
tuya; vuelve a entrar y la lista arranca con una sola fila, la de este PC.

Si prefieres el atajo, desde `MeloraServer/`:

```bash
docker compose exec postgres psql -U postgres -d melora -c "update session set revoked_at = now(), revoke_reason = 'user_revoked_all' where revoked_at is null"
```

No puedo hacerlo yo: no tengo permiso de escritura sobre tu base de datos, y me
parece correcto no tenerlo.

### TEST M5-A — La dirección del servidor ya está escrita

**Pasos:** abre la app.

**Lo que debe pasar:** la pantalla de conexión aparece **con la dirección de tu
servidor ya puesta**. Solo tienes que darle a conectar.

**Por qué:** lo pediste tú al probar M4. La dirección no es un secreto y
olvidarla no protegía nada, solo te obligaba a teclearla cada vez.

**Falla si:** el campo sale vacío.

### TEST M5-B — Un oyente ve menos que tú

**Este es el caso que demuestra M5.** Hazlo con calma.

**Pasos:**
1. Entra con **tu cuenta**. Ve a Ajustes (o a tu Perfil en móvil) y fíjate en que
   **está el bloque de administración**.
2. Cierra sesión.
3. Entra con **`marta`**. Mira en el mismo sitio.

**Lo que debe pasar:** con `marta`, **el bloque de administración no está**. No
aparece atenuado ni da error: sencillamente no existe para ella.

**Falla si:** `marta` ve el bloque de administración, o si tú dejas de verlo.

### TEST M5-C — Y si intenta entrar igualmente · **ya cubierto, no lo pruebes**

> **El owner no pudo ejecutarlo** (2026-09-28) porque a un oyente **no se le
> muestra el acceso**, que es precisamente el comportamiento correcto. Y le
> dije que lo comprobaría contra el servidor: **me equivoqué al decirlo**. En
> M5 ninguna ruta del servidor exige todavía un permiso —los endpoints
> administrativos son M24a en adelante—, así que ahí no hay nada que denegar.
> Lo que había que verificar es la pantalla.
>
> Cubierto con cuatro pruebas de interfaz, una por sección: un oyente que
> llega a `/admin/users`, `/admin/queue`, `/admin/storage` o
> `/admin/providers` ve la pantalla restringida, su texto **no nombra** lo que
> hay al otro lado, y el Owner sí entra —esto último para que las otras tres
> no pudieran pasar con la pantalla rota para todo el mundo—. Comprobado
> además que las cuatro se ponen en rojo si se rompe el control de acceso.

**Lo que debe pasar:** una pantalla que dice que no tienes acceso, **sin
explicar qué hay detrás**.

**Por qué es escueta a propósito:** decirle a quien no puede entrar qué es
exactamente lo que se está perdiendo es darle el mapa de tu instancia.

### TEST M5-D — Una sola sesión por aparato

**Pasos:**
1. Entra con tu cuenta.
2. Mira Ajustes → Account → **Active sessions** y cuenta las filas.
3. Cierra la app del todo y vuelve a abrirla, entrando otra vez.
4. Vuelve a mirar la lista.

**Lo que debe pasar:** **no crece**. Este PC sigue apareciendo una sola vez.

**Por qué:** es lo que pediste tras ver dos entradas del mismo ordenador. Tu
propuesta era registrar la MAC; no se puede —Android e iOS no la dan, y cambia
según te conectes por cable o por wifi—, así que la app genera su propio
identificador, que no dice nada de tu máquina y desaparece si reinstalas.

**Falla si:** cada vez que entras aparece una fila nueva.

### TEST M5-E — El año de alta de tu cuenta

> **Corregido el 2026-09-28 tras la primera vuelta del owner.** Este caso
> decía "aparece tu rol (Owner)" y estaba **mal escrito por mí**: el rol del
> usuario actual **no se pinta en ninguna pantalla** de la interfaz aprobada.
> Lo di por hecho sin comprobarlo. Lo único que muestra roles es la lista de
> usuarios de administración, que hoy son datos de ejemplo.

**Pasos:** mira la cabecera de tu perfil o de Ajustes.

**Lo que debe pasar:** el año que aparece en "Listener since ####" es **el año
real de alta de tu cuenta**, no uno inventado. Antes salía el del usuario de
ejemplo.

**La etiqueta cambió el 2026-09-28.** Antes decía "Listener since ####", texto
fijo del diseño aprobado. Desde M5, "Listener" es además el nombre de un rol de
verdad, así que un Owner leía su propio perfil y entendía que era oyente — te
pasó a ti a la primera. Ahora pone **"Member since ####"**, que no colisiona
con ningún rol y dice lo mismo que el diseño quería decir. Es una palabra: la
fila, su sitio y su forma no cambian.

**Falla si:** el año no es el de alta de tu cuenta.

---

## D. Si algo se queda a medias

Salir y volver a entrar resuelve casi todo: Ajustes → Sign out.

Si quieres empezar de cero con las sesiones, desde `MeloraServer/`:

```bash
docker compose exec postgres psql -U postgres -d melora -c "update session set revoked_at = now(), revoke_reason = 'user_revoked_all' where revoked_at is null"
```

Y para borrar la cuenta de prueba cuando ya no la necesites:

```bash
docker compose exec postgres psql -U postgres -d melora -c "delete from app_user where username = 'marta'"
```

---

## E. Critical Regression

**MeloraServer:** M1 a M4 intactos — arranque, migraciones bajo bloqueo, los
tres roles de PostgreSQL, handshake, modelo de error, límites, login, sesiones y
rotación de refresh. El login cambia de forma **aditiva**: acepta un campo nuevo
opcional y sigue funcionando sin él.

**MeloraClient:** ninguna pantalla se rediseña. Cambia lo que deciden por dentro
el bloque de administración, la pantalla de administración, las cifras de
instancia y la pantalla de conexión. Lo que ves con tu cuenta debería ser casi
idéntico a ayer — y esa es justamente la señal de que los permisos reales
coinciden con los que la app se inventaba para ti.

Se retiró el **selector de rol** del panel *M0 demo states*. El resto del panel
sigue ahí: otros milestones lo necesitan.

---

## F. Logs / Diagnostics

| Qué | Dónde |
|---|---|
| Permisos denegados | `docker compose logs api` (línea `authz.denied`) |
| Tus cuentas y sus roles | `docker compose exec postgres psql -U postgres -d melora -c "select username, role, status from app_user"` |
| Tus sesiones y su aparato | `docker compose exec postgres psql -U postgres -d melora -c "select device_name, device_id is not null as con_aparato, revoked_at is null as viva, revoke_reason from session order by created_at desc limit 10"` |
| Qué envía la app | la consola de `flutter run` |

El registro de una denegación dice **qué permiso faltaba**, porque eso lo
necesitas tú como operador. La respuesta que recibe el usuario **no lo dice**:
enumerarle lo que le falta sería describirle la instancia.

---

## G. Known Issues

1. **Los cambios de permisos no se auditan.** El diario de auditoría es M5b y
   no se puede rellenar hacia atrás.
2. **No hay forma de conceder o quitar un permiso suelto.** La tabla existe y
   se usa, pero quien la escriba es M24a.
3. **Cambiar el rol de alguien no se refleja hasta que reinicie la app.** No
   hay caché de sesiones ni canal de avisos todavía.
4. **Las cuatro secciones de administración enseñan datos de ejemplo**, no
   están vacías, y eso confunde más: la lista de usuarios muestra tres cuentas
   inventadas con roles inventados —`Marta` sale como *Admin* cuando en tu
   servidor es oyente— y unas invitaciones que no existen. Son usuarios
   (M24a), almacenamiento y proveedores (M24b) y cola (M24c). M5 decide
   **quién llega** a esas pantallas, no qué hay dentro.
5. **El rol del usuario actual no se muestra en ninguna parte.** La interfaz
   aprobada no tiene ese elemento. El servidor ya lo envía y lo usará M24a.
6. **La cabecera dice "Member since ####", no "Listener since"**, que es lo
   que pone el diseño aprobado. Desviación consciente decidida por el owner el
   2026-09-28: la palabra colisionaba con el nombre de un rol real y él mismo
   la confundió con el suyo al probar.
7. **La foto de perfil y el recuento de pistas siguen siendo de ejemplo.** No
   se pintan en ninguna pantalla que dependa de ellos, así que no engañan; la
   fecha de alta, que sí se pinta, ya es la real.
8. **Las cifras de la instancia** (12.480 pistas, 186 álbumes, 1,2 TB) son de
   ejemplo: el catálogo es M6 y el uso de disco real es M24b.
9. **Un cliente sin almacén seguro no puede tener identificador de aparato**,
   así que volvería a acumular una sesión por arranque. No te afecta en
   Windows.
10. **Ninguna ruta del servidor exige todavía un permiso concreto**, porque no
    hay endpoints administrativos. El mecanismo está construido y probado, y
    una comprobación de arquitectura impide que el primero que llegue pueda
    declarar una cosa y comprobar otra.
11. **Sigue habiendo solo dos usuarios**, y uno es de prueba.

---

## H. Approval Request

M5 está listo para tu validación: cinco casos, y el segundo es el que importa.

No avanzaré a M6 —el catálogo, donde por fin aparece música de verdad— hasta que
respondas **APROBADO**.
