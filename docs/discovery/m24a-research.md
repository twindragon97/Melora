# M24a — Investigación de referencia: administración de usuarios y cuenta propia

Fecha de verificación: **2026-11-06**. Pieza de investigación; no diseña ni implementa.
Responde a las preguntas marcadas [SPOTIFY] / [AUTOALOJADO] de `m24a-inventory.md` §4.

Regla aplicada: `.claude/rules/look-at-spotify-first.md`. Para la **cuenta propia** la referencia es
Spotify. Para la **administración multiusuario** Spotify no aplica (no es autoalojado ni tiene
administradores), así que la referencia son Jellyfin, Navidrome, Plex y, cuando ayuda, Emby y
Audiobookshelf.

Tipos de fuente usados en todo el documento:

- **[OFICIAL]** documentación o ayuda del fabricante.
- **[CÓDIGO]** código fuente del proyecto (primario, pero no es documentación ni promete estabilidad).
- **[TERCERO]** herramienta o guía de un tercero (p. ej. jfa-go, blogs, proveedores de hosting).
- **[FORO]** foros/comunidad (incluye respuestas de moderadores de Spotify Community).

Las **etiquetas exactas** (textos de botones) se citan cuando una fuente oficial las da, y aun así
pueden variar entre versiones e idiomas; la **estructura** (qué acciones existen y en qué orden) es lo
que se toma como decisión.

Páginas que se intentaron y **no** devolvieron contenido (404, 403, página no encontrada o
certificado roto), y que por tanto **no** se citan como fuente: `support.spotify.com/us/article/sign-out-everywhere/`,
`support.spotify.com/us/article/private-session/`, `support.plex.tv/articles/201105738-…`,
`support.plex.tv/?p=39096`, `docs.audiobookshelf.org/…/user-management`, README de jfa-go en
git.hrfee.pw, `EmbySupport/Emby.Docs/…/Password-Reset.md`, `DefaultPasswordResetProvider.cs` de Jellyfin.
Lo que se dice de ellas sale sólo de fragmentos de buscador y se marca así.

---

## 1. Invitaciones sin correo (Q-4, Q-7, Q-8, Q-18)

**Spotify.** No aplica (cada persona crea su propia cuenta; no hay administrador que invite).

**Jellyfin.** [OFICIAL] El administrador crea el usuario directamente en *Dashboard → Users* con el
botón `+`; «All newly created users are hidden by default» (ocultos en la pantalla de login). La
contraseña se fija después, en la pestaña *Password* del usuario. **No hay mecanismo nativo de
invitación.** [TERCERO] La invitación por enlace la añade **jfa-go**, un servicio aparte: enlaces
limitados por **tiempo o número de usos**, cada invitación aplica un **perfil** (acceso a
bibliotecas, transcodificación…), y la invitación puede fijar una **caducidad de la cuenta**
(desactivar, borrar o ambas). La revocación de invitaciones no aparece en la página consultada.

**Navidrome.** [OFICIAL] Sin invitaciones. El primer admin se crea en la web al primer arranque;
el resto, por la interfaz de administración o por CLI `navidrome user create --username … [--admin]
[--email] [--name] [--library-ids]`; **la contraseña se pide por terminal dos veces, no hay flag de
contraseña**. (La pantalla web de usuarios no se pudo confirmar en documentación oficial; ver huecos.)

**Plex.** [OFICIAL, por fragmento de buscador] Invitación **por email o nombre de usuario de
plex.tv** (la cuenta vive en plex.tv, no en el servidor). Las enviadas aparecen en una fila
**«Requests Sent»** separada de los amigos ya aceptados, desde la que se **cancelan**. El receptor
acepta o rechaza en «Library Invitations Received». [FORO] Invitaciones «pending» que no se limpian,
invitaciones fantasma («This user is already invited» sin aparecer en ninguna lista), y la
solución habitual es borrar y reinvitar.

**Audiobookshelf.** [OFICIAL] «Admins can create new users through the server settings». Sin
invitaciones.

**Emby.** [FORO] Invitación vía Emby Connect (cuenta en emby.media); hilos de 2019–2021 dicen que la
pantalla no aparecía. Poco fiable como referencia.

**Patrón común.**
- Estructura: las apps **autoalojadas sin cuenta en la nube** (Jellyfin, Navidrome, Audiobookshelf)
  **crean el usuario directamente** con contraseña fijada por el admin; ninguna trae invitaciones de
  serie. La invitación aparece cuando hay una **identidad externa** (Plex, Emby Connect) o una
  **herramienta añadida** (jfa-go).
- Donde hay invitaciones, las **pendientes van en una lista aparte** de los usuarios (Plex «Requests
  Sent»), no como una fila más de usuario con rol «Invited».
- Las invitaciones de jfa-go **caducan por tiempo o usos**; Plex permite **cancelar** las pendientes.
- Nadie de los consultados muestra las invitaciones terminales (aceptadas/caducadas) en la UI
  principal. Sin evidencia sobre retención visible (Q-18).

**Recomendación para Melora (propuesta).**
- Mantener la invitación (ya está en el modelo, ADR-0006 §7) como **enlace/código de un solo uso,
  con caducidad y revocable**, compartido sin SMTP (copiar / hoja de compartir del sistema / QR). Es
  la forma jfa-go, que es exactamente el hueco «autoalojado sin correo».
- **Pendientes en una sección aparte** («Invitations» o equivalente) bajo la lista de cuentas, con
  acción *Revoke*; no como rol. Esto resuelve el recuento «4 accounts · 1 invite pending» sin mentir
  sobre el modelo (Q-7).
- Q-8: el **alta directa con contraseña temporal** es el patrón dominante en Jellyfin/Navidrome/ABS.
  Si se ofrece, que la contraseña inicial obligue a cambiarla en el primer login (propuesta; ninguna
  referencia oficial lo documenta, Navidrome tiene un prefijo «autogen» en código que exime de la
  contraseña actual en el primer cambio, [CÓDIGO]).
- Q-18: listar **sólo pendientes** en la UI; las terminales quedan en auditoría (propuesta).

---

## 2. Detalle de usuario en administración (Q-3, Q-9, Q-22)

**Spotify.** No aplica (sin administración). Lo más cercano, Spotify Family/Duo, no es comparable.

**Jellyfin.** [OFICIAL] Abrir el usuario o su menú `…` lleva a **pestañas**: *Profile*, *Library
Access*, *Parental Control*, *Password*; los cambios se guardan con *Save*. **Delete** está en el
submenú `…`. **Permisos individuales por casilla**, no sólo rol: «Allow this user to manage the
server» (administrador), acceso remoto, borrado de medios (global o por biblioteca), descargas,
control remoto de otros usuarios/dispositivos, transcodificación, límite de bitrate, acceso desde
dispositivos nuevos con aprobación. **«Disable this user»** está en *Additional options* del perfil,
separado de *Delete*. Bloqueo tras N intentos fallidos: el usuario queda desactivado y el admin lo
reactiva desmarcando la casilla.

**Navidrome.** [OFICIAL CLI] Sólo un booleano **admin/regular** y **bibliotecas**. `user edit
--set-admin|--set-regular|--set-password|--email|--name|--library-ids`; `user delete` **sin
confirmación**. **No existe «desactivar»**. [CÓDIGO] `persistence/user_repository.go`: un admin cambia
la contraseña de otro sin comprobación alguna; borrar no comprueba si es uno mismo ni el último admin.

**Plex.** [OFICIAL, fragmento] Por usuario compartido: elegir bibliotecas (todas o algunas) y
**restricciones** (requieren Plex Pass). Quitar al usuario = quitar el amigo/compartición.

**Audiobookshelf.** [OFICIAL] Tipos **Root / Admin / User / Guest** (Guest = User que no puede cambiar
su contraseña). Permisos por usuario y acceso por biblioteca y por etiquetas. «Users can also be
disabled to retain the user account but prevent authentication». [TERCERO, resumen del código]
banderas individuales como *download* y *delete*.

**Patrón común.**
- Estructura: **rol base + concesiones individuales** en Jellyfin y Audiobookshelf; Navidrome es el
  extremo mínimo (sólo admin sí/no + bibliotecas).
- **Desactivar y borrar son acciones distintas y en sitios distintos**: desactivar es un estado
  editable dentro del perfil (casilla), borrar es una acción destructiva en un menú. Navidrome no
  tiene desactivar.
- El detalle es **una página completa con secciones/pestañas**, no una hoja ni un menú contextual.
- Ninguna referencia consultada documenta si las acciones no permitidas se ocultan o se deshabilitan.

**Recomendación para Melora (propuesta).**
- Detalle de usuario **a pantalla completa** con secciones (perfil/rol, permisos, seguridad/credencial,
  zona de peligro). Desactivar como **interruptor de estado** reversible; *Eliminar* aparte, al final,
  con confirmación fuerte y reauth (Q-22).
- Q-9: exponer **sólo las concesiones con efecto real** (hoy `downloads.request`, D-35) como
  interruptores dentro de «Permisos», encima del rol. Coincide con Jellyfin/ABS y con D-46 (no
  ajustes sin función).
- Q-3 (ocultar frente a deshabilitar): sin referencia; propuesta propia: **ocultar** lo que el rol del
  actor nunca podrá hacer y **deshabilitar con motivo** lo que bloquea el estado del objetivo (p. ej.
  «es el Owner»).

---

## 3. Reset de contraseña sin SMTP, por admin y sin admin (Q-10, Q-11)

**Spotify.** [OFICIAL] Recuperación sólo por **email** (enlace de restablecimiento; también acepta
nombre de usuario para localizar la cuenta). Si no hay acceso al correo: «recupera el acceso a ese
correo» o «crea otra cuenta de Spotify y vuelve a empezar». Fuente:
<https://support.spotify.com/article/reset-password/>, <https://support.spotify.com/us/article/change-password/>.

**Jellyfin.**
- Por admin: [OFICIAL] la pestaña *Password* permite al admin **fijar o cambiar** la contraseña;
  «Reset Password» deja al usuario **entrar sin contraseña** (sin contraseña hasta que fije una).
- Sin admin: [FORO + TERCERO] «Forgot Password» en el login escribe un fichero
  `passwordreset-*.json` con un **PIN** en el directorio de datos del servidor; sólo funciona desde la
  **red local** (jfa-go documenta un truco de `X-Forwarded-For` para saltarlo). Es decir: el
  «olvidé mi contraseña» exige acceso al disco del servidor = es, en la práctica, el admin.

**Emby.** [FORO] Mismo mecanismo (`passwordreset.txt` con PIN, ~10 min, sólo en red local); hilos
reportan que al canjear el PIN **se borraron las contraseñas de varios usuarios** y que hubo un fallo
de seguridad que permitía leer el PIN (ZSL-2017-5403). Antipatrón.

**Navidrome.** [OFICIAL] Admin: `user edit --set-password` (CLI) o la web. Sin «olvidé mi
contraseña». [TERCERO] «there is no forgot password mechanism» (guía de ultra.cc).

**Plex.** [OFICIAL, fragmento] Cuenta en la nube: reset por email; al restablecer hay una casilla
**«Sign out connected devices after password change»**, y pedir un nuevo reset **invalida los
anteriores**.

**Patrón común.**
- Estructura: **sin servidor de correo, la recuperación es siempre por el administrador** (fija la
  contraseña directamente) o por **acceso físico al servidor** (PIN en fichero, CLI). Nadie ofrece
  autoservicio real sin canal externo.
- El reset «a contraseña vacía» de Jellyfin y el PIN en disco de Emby son atajos con historial de
  problemas.

**Recomendación para Melora.**
- Q-10: el admin genera un **token de reset de un solo uso, de vida corta, mostrado una vez**, que el
  usuario canjea en la pantalla de conexión (lo ya modelado). Mejor que fijar la contraseña él mismo
  (el admin no llega a conocerla) y que el «sin contraseña» de Jellyfin. Generar uno nuevo invalida el
  anterior (patrón Plex). El canje revoca las sesiones del usuario (propuesta). Esto exige ampliar la
  lista pública de ADR-0011 §6 con su límite de tasa — decisión de ADR.
- Q-11: **confirmar recuperación sólo vía admin** y *break-glass* por CLI para el Owner (equivale al
  `navidrome user edit --set-password`). Texto en el login del tipo «¿Olvidaste la contraseña? Pide a
  un administrador que la restablezca» (propuesta; Spotify no tiene un texto equivalente porque usa
  email).

---

## 4. Cuenta propia en Spotify (Q-1, Q-6, Q-12, Q-13, Q-14)

Todo lo de esta sección es [OFICIAL] salvo donde se indica.

**Cambiar contraseña (Q-6).** *Account → Security and privacy → Change password*: **contraseña actual
+ nueva dos veces**, «Set new password».
<https://support.spotify.com/us/article/change-password/>. **La página no dice si cierra las demás
sesiones**; no se infiere. [FORO] Moderadores de Spotify Community recomiendan **cambiar la contraseña y
después pulsar «Sign out everywhere»**, lo que sugiere que el cambio no las cierra por sí solo (no
confirmado oficialmente). Plex, en cambio, ofrece la casilla «Sign out connected devices after password
change» [OFICIAL, fragmento].

**Sign out everywhere.** Página de cuenta → *Security and privacy* → **Sign out everywhere** →
confirmar. Cierra móvil, tableta, reproductor web y escritorio a la vez; **no incluye dispositivos
asociados** (altavoces, consolas, TV), que se quitan uno a uno en la página de apps («Remove access»).
No dice cuánto tarda. <https://support.spotify.com/article/how-to-log-out/>

**Cambiar email (Q-13).** *Edit personal info* → Email → **confirmar contraseña** → *Save profile*. En
la app: Settings and privacy → Account → tocar el email.
<https://support.spotify.com/km-en/article/change-email-address>. [TERCERO] se envían correos de
confirmación a la dirección antigua y a la nueva (no visto en la página oficial consultada).

**Borrar la cuenta (Q-14).** Autoservicio: «Close your account and delete your data»
(`spotify.com/account/close/`). Envía un enlace de **reactivación válido 7 días**; pasado ese plazo
empieza el borrado y no hay vuelta atrás; el email se puede reutilizar a los **14 días**. Alternativa
ofrecida: bajar a plan gratuito. <https://support.spotify.com/us/article/close-account/>

**2FA (Q-12).** [TERCERO/FORO] Desde 2024, código de un solo uso **por email** a una parte de cuentas
normales, **sin ajuste para activarlo/desactivarlo** y sin apps TOTP; las cuentas de artista sí tienen
2FA completo. Hilos de 2025 en Spotify Community siguen pidiéndolo. **Sin página oficial encontrada:
no verificado.**

**Privacidad e historial (Q-1).**
- *Private session*: se activa en *Listening activity*; **se apaga sola a las 6 horas o al reiniciar
  la app**; mientras está activa no aparece en *Friends Activity*, no actualiza los artistas
  recientes del perfil, **no personaliza recomendaciones ni cuenta para Wrapped**.
  <https://support.spotify.com/sa-en/article/private-listening/>
- *Listening activity* (compartir con seguidores): apagado por defecto, se aplica a todos los
  dispositivos, se puede limitar a quién.
  <https://support.spotify.com/us/article/listening-activity/>
- **Borrar el historial de escuchas: no existe.** [FORO] Respuestas marcadas como de personal de
  Spotify: «there's currently no way to delete the listening history»; [TERCERO] la vía es una
  solicitud de derechos de privacidad, sin garantía de borrar entradas concretas. Ninguna página
  oficial lo afirma ni lo niega.

**Patrón y recomendación para Melora.**
- Q-6: pedir **contraseña actual** (Spotify, Navidrome [CÓDIGO]). Propuesta: que la contraseña actual
  en el cuerpo **cuente como reautenticación** y que el cambio **revoque las demás sesiones y conserve
  la actual** (patrón Plex hecho por defecto, en vez de los dos pasos manuales de Spotify). Journal
  `credential_changed`.
- Q-1: Spotify confirma el modelo ya aprobado (D-169/D-171): **sin borrado de historial y con «Private
  session»**. La investigación no aporta motivo para reabrir D-169; la mención de D-327 a «borrar
  historial» es decisión del owner, no de esta pieza.
- Q-12: **ocultar** la fila de 2FA (Spotify tampoco la ofrece al usuario normal; D-46).
- Q-13: si el email existe y es editable, **pedir contraseña** como Spotify; sin SMTP no hay correo de
  confirmación, así que el email no debe usarse como identificador de recuperación (propuesta).
- Q-14: Spotify ofrece **autoborrado con plazo de gracia de 7 días**. Propuesta para Melora:
  autoborrado para Listener/Admin con reauth y confirmación escrita; el Owner sólo tras transferir. El
  plazo de gracia es opcional y añade estado (decidir con el owner).

---

## 5. Transferencia de propietario (Q-19)

**Spotify.** No aplica.

**Jellyfin.** Sin función documentada. [FORO] «there can be only one admin account» (afirmación de
foro, falsa en la práctica: la casilla de administrador puede marcarse en varios); se reporta que
Jellyfin **impide quitarse el permiso de administrar si se es el único admin**; recuperación por
reejecutar el asistente inicial.

**Navidrome.** Sin función. [OFICIAL] la CLI **no borra al último usuario**. [CÓDIGO] no hay guarda
contra degradarse uno mismo ni contra borrar al último admin por la API.

**Plex.** [OFICIAL, fragmento] Si el **admin de Plex Home se va, el Home se destruye** y los
usuarios gestionados se borran de forma permanente. [FORO] El cambio de propietario del servidor se hace
**desreclamando y reclamando** con otra cuenta (con acceso local), y hay que volver a compartir
bibliotecas.

**Audiobookshelf.** [OFICIAL] **Root**: la cuenta de admin original; «Admins cannot edit this
account». Sin transferencia documentada.

**Patrón común.** Ninguna referencia tiene una transferencia de propietario guiada. Las que distinguen
un propietario (ABS Root, Plex) lo **protegen de los demás admins**, y la salida es destructiva o
manual. La única guarda consistente es **no quedarse sin administrador**.

**Recomendación para Melora (propuesta, por definición: no hay referencia).** Pantalla dedicada
desde el detalle del usuario destino: **reauth del Owner + escribir el nombre del destinatario**;
texto explícito de las consecuencias (el antiguo Owner pasa a Admin; el nuevo cierra sesión y vuelve a
entrar). Al volver, el nuevo Owner ve un aviso único de que ahora es propietario. Nunca permitir que
el sistema quede sin Owner.

---

## 6. Registro de auditoría/actividad para admins (Q-21)

**Spotify.** No aplica.

**Jellyfin.** [FORO, respuesta de mantenedor] La actividad de usuarios (inicios de sesión,
reproducciones, cambios) se guarda en **base de datos**, no en los logs de texto; el **Dashboard**
muestra un panel corto y un enlace **«Activity»** en la barra lateral con la tabla completa. [TERCERO]
el panel corto muestra unos 10 eventos; la tabla crece indefinidamente salvo la tarea programada
«Clean Activity Log».

**Navidrome / Plex / Audiobookshelf.** Sin pantalla de auditoría administrativa documentada en las
fuentes consultadas (Plex tiene un panel de actividad de reproducción, no de cambios de cuentas;
no verificado en fuente oficial).

**Patrón común.** Sólo Jellyfin tiene un registro de actividad en la UI, como **lista cronológica en
el panel de administración con resumen + vista completa**, y mezcla actividad de uso con eventos
administrativos.

**Recomendación para Melora (propuesta).** Pantalla de auditoría **sólo lectura**, cronológica
inversa, con filtro por tipo/actor, entrando desde Administración. Puede ir a M24b sin pérdida: los
eventos se registran desde M24a y la pantalla los lee después. Si entra en M24a, que sea la vista
mínima (lista paginada).

---

## 7. Desactivar a un usuario conectado (Q-17)

**Jellyfin.** [OFICIAL] «If you disable a user, they will be kicked off the server immediately and
unable to login until the option is deselected» (<https://jellyfin.org/docs/general/server/users/>);
y «Blocks the user from logging in, existing connections will be abruptly terminated»
(<https://jellyfin.org/docs/general/server/users/adding-managing-users>).

**Audiobookshelf.** [OFICIAL] desactivar «prevent[s] authentication»; no dice si corta sesiones vivas.

**Navidrome.** No tiene desactivar.

**Spotify** (análogo, sobre la propia cuenta). «Sign out everywhere» no indica plazo; excluye
dispositivos asociados.

**Patrón común.** La referencia oficial más clara (Jellyfin) **expulsa al momento**. Es la expectativa
que tendrá quien pruebe.

**Recomendación para Melora.** Desactivar debe **cortar al momento**: revocar sesiones y refresh
tokens y avisar al cliente (evento `account.permissions_changed` / cierre) para que vuelva a la
pantalla de conexión con un mensaje. Si la caché con `NOTIFY` de ADR-0006 §5 no existe aún, la
expulsión tarda hasta lo que dure el access token (≤ 15 min) y eso **contradice el patrón**: o se
construye en M24a o se dice explícitamente al owner antes de que lo pruebe (verificación técnica,
no de producto).

---

## Huecos de la investigación

- Pantalla **web de usuarios de Navidrome**: no se encontró documentación oficial; sólo CLI y código.
- Artículos oficiales de **Plex** (compartir servidores, Plex Home) bloqueados (403): lo de Plex sale
  de fragmentos de buscador de esas páginas y de foros.
- **Spotify**: no se encontró fuente oficial sobre si cambiar la contraseña cierra otras sesiones,
  sobre 2FA ni sobre borrado de historial.
- **Jellyfin** «Forgot password»: duración del PIN y restricción a red local sólo por foro/terceros
  (el fichero de código fuente no se pudo descargar).
- Ninguna referencia documenta **ocultar frente a deshabilitar** acciones no permitidas.

---

## Tabla resumen

| Pregunta | Referencia principal | Recomendación (P = propuesta propia) |
|---|---|---|
| Q-1 historial/privacidad | Spotify oficial: Private session 6 h; sin borrado de historial (foro) | Mantener D-169/D-171; reabrir es decisión del owner |
| Q-3 detalle de usuario | Jellyfin oficial: página con pestañas, borrar en menú | Pantalla completa por secciones; ocultar lo imposible por rol, deshabilitar con motivo lo bloqueado por estado (P) |
| Q-4 invitación | Jellyfin/Navidrome/ABS crean directo; jfa-go y Plex invitan | Enlace/código de un uso, caduca, revocable, compartir sin SMTP (P, forma jfa-go) |
| Q-6 cambiar contraseña | Spotify oficial: pide la actual; Plex: casilla cerrar otras sesiones | Pedir la actual = reauth; revocar las demás sesiones, conservar la actual (P) |
| Q-7 «Invited» | Plex: «Requests Sent» aparte | Sección de invitaciones aparte, no rol |
| Q-8 alta directa | Patrón dominante autoalojado | Ofrecerla con contraseña temporal de cambio obligatorio (P) |
| Q-9 concesiones | Jellyfin/ABS: rol + permisos individuales | Exponer sólo `downloads.request` como interruptor |
| Q-10 reset ajeno | Jellyfin: admin fija o vacía contraseña | Token de un uso mostrado una vez; nuevo invalida anterior; ampliar ADR-0011 §6 (P) |
| Q-11 recuperación sin admin | Nadie lo hace sin canal externo | Sólo vía admin + break-glass CLI para Owner; texto en login (P) |
| Q-12 2FA | Spotify sin ajuste visible (no oficial) | Ocultar la fila (D-46) |
| Q-13 email | Spotify oficial: editar con contraseña | Editable con contraseña si existe; no usarlo para recuperación (P) |
| Q-14 borrar mi cuenta | Spotify oficial: autoborrado, gracia 7 días | Autoborrado con reauth para no-Owner; plazo de gracia a decidir (P) |
| Q-17 desactivar conectado | Jellyfin oficial: expulsión inmediata | Expulsar al momento; si no hay `NOTIFY`, avisar al owner del retraso |
| Q-18 invitaciones terminales | Sin referencia | Mostrar sólo pendientes; terminales en auditoría (P) |
| Q-19 transferir Owner | Ninguna lo guía; ABS protege Root | Reauth + escribir nombre + aviso al nuevo Owner; nunca sin Owner (P) |
| Q-21 auditoría | Jellyfin: Activity en el dashboard (foro) | Lista sólo lectura filtrable; puede ir a M24b (P) |
| Q-22 desactivar vs eliminar | Jellyfin: casilla de estado vs acción en menú | Interruptor reversible en el perfil; eliminar en zona de peligro con reauth |

## Fuentes

Oficiales:
- Spotify — cambiar contraseña: <https://support.spotify.com/us/article/change-password/>
- Spotify — restablecer contraseña: <https://support.spotify.com/article/reset-password/>
- Spotify — cerrar sesión / Sign out everywhere: <https://support.spotify.com/article/how-to-log-out/>
- Spotify — cambiar email: <https://support.spotify.com/km-en/article/change-email-address>
- Spotify — cerrar cuenta: <https://support.spotify.com/us/article/close-account/>
- Spotify — Private session: <https://support.spotify.com/sa-en/article/private-listening/>
- Spotify — Listening activity: <https://support.spotify.com/us/article/listening-activity/>
- Jellyfin — usuarios: <https://jellyfin.org/docs/general/server/users/>
- Jellyfin — añadir y gestionar usuarios: <https://jellyfin.org/docs/general/server/users/adding-managing-users>
- Navidrome — CLI `user`: <https://www.navidrome.org/docs/usage/admin/cli/user/>
- Audiobookshelf — usuarios: <https://www.audiobookshelf.org/guides/users>
- Plex (vía fragmento de buscador): <https://support.plex.tv/articles/friends/>,
  <https://support.plex.tv/articles/account-requires-password-reset/>, <https://support.plex.tv/?p=46675>

Código fuente:
- Navidrome `persistence/user_repository.go`: <https://raw.githubusercontent.com/navidrome/navidrome/master/persistence/user_repository.go>

Terceros:
- jfa-go (invitaciones para Jellyfin): <https://github.com/hrfee/jfa-go>
- jfa-go wiki, reset fuera de red local: <https://wiki.jfa-go.com/docs/pwr/remote-network>
- 2FA de Spotify (2024): <https://androidauthority.com/spotify-offers-horrible-2fa-3459852>,
  <https://www.techspot.com/news/103793-spotify-adding-two-factor-authentication-normal-users.html>
- Historial de Spotify: <https://www.technobezz.com/how-to-manage-your-spotify-listening-history-and-privacy>
- Navidrome sin «forgot password»: <https://docs.ultra.cc/books/navidrome/page/navidrome/revisions/4111>
- Jellyfin dashboard (actividad): <https://jellywatch.app/blog/jellyfin-dashboard-complete-admin-guide-every-setting-2026>

Foros:
- Spotify Community, Sign out everywhere: <https://community.spotify.com/t5/Accounts/Sign-out-everywhere/m-p/850811/highlight/true>
- Spotify Community, borrar historial: <https://community.spotify.com/t5/Accounts/Remove-Spotify-history/m-p/4989124/highlight/true>
- Spotify Community, 2FA: <https://community.spotify.com/t5/Live-Ideas/All-Platforms-Other-2-Factor-Authentication/idi-p/1017889/page/91>
- Jellyfin, registro de actividad: <https://forum.jellyfin.org/t-user-login-activity-log>
- Jellyfin, PIN de reset: <https://forum.jellyfin.org/t-password-reset-how-does-this-json-file-work?pid=72729>
- Jellyfin, cambiar admin: <https://forum.jellyfin.org/t-can-i-change-the-admin-user-without-issues?pid=18130>
- Emby, reset por fichero: <https://emby.media/community/topic/74794-password-reset-cant-locate-passwordresettxt-on-my-server>
- Plex, transferir propietario: <https://forums.plex.tv/t/transfer-ownership-of-plex-server-to-another-user/168791>
- Plex, invitaciones pendientes: <https://forums.plex.tv/t/added-friend-to-pms-stays-pending/188905>,
  <https://forums.plex.tv/t/orphaned-ghost-pending-invitation-this-user-is-already-invited-error-but-user-appears-nowhere/934038>
