/// Único punto de la app que construye un `Dio`. Nada
/// fuera de `lib/data/api/` importa `package:dio`; lo comprueba
/// `test/architecture/dio_confinement_test.dart`.
library;

import 'package:dio/dio.dart';

import 'client_version.dart';

/// Tiempo de espera de toda petición de este `Dio`. Se fijó para el
/// handshake y es un límite corto: el usuario está mirando una pantalla de
/// "conectando" y un servidor que no responde debe fallar en segundos.
const Duration kHandshakeTimeout = Duration(seconds: 8);

/// Construye el `Dio` de la app. [platformName] llega ya resuelta por quien
/// conoce la plataforma real (`LayoutResolver.platformName`): esta capa no
/// consulta la plataforma por su cuenta.
Dio createMeloraDio({required String platformName}) {
  return Dio(
    BaseOptions(
      connectTimeout: kHandshakeTimeout,
      sendTimeout: kHandshakeTimeout,
      receiveTimeout: kHandshakeTimeout,
      // Sin esto, `IOHttpClientAdapter` (el adaptador real en Android y
      // Windows) reenvía `followRedirects`/`maxRedirects` tal cual a
      // `dart:io HttpClientRequest`, que por defecto sigue hasta 5 saltos
      // (verificado con un servidor local real devolviendo un 302: sin este
      // flag, la petición efectiva viaja al destino de `Location`, no al host
      // que escribió el usuario).
      // `detectSecurity` solo evalúa la URL escrita por el usuario, así que
      // un salto a HTTP o a otro host pasaría inadvertido para esa
      // comprobación. Este `Dio` es el de toda la app y puede llevar
      // `Authorization`, y una redirección seguida reenviaría esa
      // credencial al destino.
      followRedirects: false,
      headers: <String, String>{
        'X-Melora-Client': buildClientHeaderValue(platformName: platformName),
      },
    ),
  );
}
