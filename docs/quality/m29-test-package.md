# M29 · Paquete de prueba: sesión, endurecimiento

Especificación `docs/specifications/m29-session-hardening.md` (D-298, D-300, D-301). **Sólo cambia la app:** el servidor sigue
igual y no hay migración. Casi todo es invisible: se trata de que nada cambie al usar la app, y de que nada cruce entre cuentas o
servidores.

## Antes de empezar

Cierra la app de escritorio que tengas abierta. Después, desde `MeloraClient`:

```bash
$env:VCToolsVersion = '14.44.35207'; flutter run -d windows
```

En el móvil hace falta la app nueva (`flutter run`).

## Qué cambia para ti

- **Si el servidor termina tu sesión,** la app va al login con `Your session ended…`. Antes te quedabas en la pantalla, sin sesión.
- **Cerrar sesión o cambiar de servidor borra del aparato tus escuchas sin enviar y tus preferencias de vista** (D-301). Si hay escuchas
  pendientes, antes te avisa de cuántas se perderían. Cerrar tu sesión desde la lista de sesiones no borra estos datos.
- **Si la sesión la termina el servidor, tus escuchas sin enviar se conservan** y se entregan cuando vuelvas a entrar. Antes se perdían.
- **«Sign out everywhere» no borra nada si el servidor falla:** te quedas dentro con un aviso. Antes cerraba aquí sin decir nada, con las
  demás sesiones vivas.
- **«Sign out» responde al instante** y termina en 2 s como mucho, con el servidor apagado incluido.
- **El último que entra manda:** al reabrir la app ya no entra un usuario anterior.
- **El token sólo sale hacia el servidor actual,** y no se pierde si el almacén falla un momento.

## Medido por mí

- **App:** 3458 pruebas y análisis limpio. Incluye pruebas de punta a punta con el controlador, el interceptor y el repositorio reales:
  tres peticiones con el token caducado hacen un solo refresco, y en el registro completo ningún token de una cuenta llega al servidor
  de la otra.
- **Servidor:** sin cambios.
- **Sin probar de extremo a extremo:** la app real contra tu servidor real. Eso es este paquete.

## Revisión y auditoría

Informe en `docs/quality/m29-review-audit.md`. La última revisión y la última auditoría dan PASS. Lo que queda abierto, con su motivo,
está en `docs/improvements.md` §40.

## Escenarios

En móvil y escritorio, salvo donde se diga.

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | **La regla principal.** Entra con «Remember this device» y usa la app más de lo que dura un token (unos 15 min) | Nada te saca y la música sigue. Cierra y abre: entras sin contraseña |
| **E2** | Con la sesión abierta, ciérrala desde otro aparato o desde la lista de sesiones de otro cliente, y sigue usando la app | Va al login con `Your session ended…`, y cierra lo que hubiera abierto, reproductor incluido |
| **E3** | **El último manda.** Entra como A con «Remember». Cierra la app. Apaga el servidor y ábrela: te quedas fuera por la red. Enciende el servidor, entra como otro usuario **sin** «Remember», cierra y abre | Pide contraseña; **no entra A** |
| **E4** | Con «Remember», «Change server» y cierra la app | Al abrir pide la dirección, y volver a ese servidor pide contraseña |
| **E5** | Con el servidor apagado, «Sign out»; luego vuelve a entrar con él encendido y prueba «Change server» con él apagado | Responde al instante y sale en 2 s como mucho |
| **E6** | Sin conexión, escucha una pista entera. Pulsa «Sign out» | Hoja con `1 listen not sent yet will be deleted.`. `Cancel` no sale ni borra. `Sign out anyway` sale. Sin escuchas pendientes, no hay hoja |
| **E7** | (Móvil) Con el servidor apagado, «Sign out everywhere» | Te quedas dentro con `Couldn't sign out everywhere…`, y no se borra nada |
| **E8** | Cambia el orden de una vista, cierra sesión y vuelve a entrar | La vista vuelve a su orden por defecto (D-301) |
| **E9** | Escucha sin conexión, cierra la sesión desde otro aparato, recupera la conexión y vuelve a entrar con esa cuenta | Las escuchas se entregan, y salen en Last.fm |

## Resultado sobre la app real (2026-10-30, modo debug)

Pruebas hechas por el orquestador en el emulador y por el owner en Windows, contra el servidor real.

| # | Android | Windows |
|---|---|---|
| E1 | Bien | Bien |
| E2 | Falló (CF-18); tras el arreglo, bien, a los 15 s | Bien |
| E3 | Bien | Bien |
| E4 | Bien | Bien, por `Change` del login |
| E5 | Bien: Sign out sale a 2,2-2,6 s y Change server hacia 2,0-2,3 s, con la latencia de `adb` incluida | Bien: `Signing out…` y una pausa, sin cronometrar. Change del login, casi al momento |
| E6 | Bien, por Change server | Hoja y `Cancel`, bien. `Sign out anyway` sin probar aquí |
| E7 | Bien | No aplica |
| E8 | Bien, por Change server | Bien, por Sign out |
| E9 | Bien, aceptada por Last.fm | Bien, aceptada por Last.fm |

**En escritorio «Change server» sólo está en el login,** no con la sesión abierta; E4 y E5 se adaptaron. E3: al reabrir sale primero la pantalla de
conexión con la dirección escrita, y después la contraseña.

## Lo que necesito que decidas o sepas

- **Texto pendiente:** si «Sign out everywhere» encuentra tu sesión ya muerta, vas al login y no se te dice que **otros aparatos pueden
  seguir dentro**. No lo he cambiado porque el texto es tuyo; está en §40.
- **Aviso de escuchas:** si la cola no se ha cargado aún, justo al abrir la app o con el almacén fallando, se cuenta 0 y se borra sin aviso.
- **Otros usuarios del aparato:** sólo se borra lo de quien sale.

## Qué necesito de ti

Para E1 a E9: **bien**, o qué viste, con pantalla y plataforma. Si todo va bien, tu **APROBADO** de M29.
