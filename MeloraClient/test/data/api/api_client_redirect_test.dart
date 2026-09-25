// B6 (revisión de seguridad de M2): `createMeloraDio` no fijaba
// `followRedirects`/`maxRedirects`, así que quedaban en el default de
// `dio` -- seguir hasta 5 saltos. `SessionController.detectSecurity` (D-48)
// solo evalúa la URL que escribió el usuario, así que un servidor que
// respondiera un 3xx a HTTPS con un `Location` en HTTP, o hacia otro host,
// hacía que la petición real viajara ahí mientras la interfaz seguía
// mostrando la conexión como segura. Este `Dio` es el de toda la app: M4 le
// añade `Authorization`, y una redirección seguida la reenviaría al
// destino.
//
// La auditoría no reprodujo esto ejecutando código -- lo dedujo del default
// documentado de `dio`. Se verifica aquí con un doble de transporte real: un
// `HttpServer` de `dart:io` en loopback (no un servidor remoto, pero
// tampoco un `HttpClientAdapter` fingido) que sirve `IOHttpClientAdapter`,
// el adaptador real que usa la app en Android y Windows. Un
// `HttpClientAdapter` fingido (como `_FakeAdapter` en
// `handshake_repository_test.dart`) no habría servido para esta prueba
// concreta: el seguimiento de redirecciones lo hace `dart:io
// HttpClientRequest` por debajo de `IOHttpClientAdapter`, no `Dio` mismo, así
// que un doble que no pase por ahí nunca lo ejercitaría.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/api_error.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';

void main() {
  test(
    'una respuesta 3xx del handshake no se sigue: error de dominio, nunca '
    'una petición al destino de Location',
    () async {
      final HttpServer server = await HttpServer.bind(
        InternetAddress.loopbackIPv4,
        0,
      );
      final List<String> hitPaths = <String>[];
      server.listen((HttpRequest request) async {
        hitPaths.add(request.uri.path);
        if (request.uri.path == '/api/v1/server') {
          request.response.statusCode = 302;
          // Un salto de esquema (a HTTP) o de host es justo lo que
          // `detectSecurity` no puede ver: solo evalúa la URL que escribió
          // el usuario, nunca la petición real que sale por la red.
          request.response.headers.set(
            'location',
            'http://evil.example/api/v1/server',
          );
          await request.response.close();
        } else {
          request.response.statusCode = 200;
          request.response.headers.contentType = ContentType.json;
          request.response.write('{"ok":true}');
          await request.response.close();
        }
      });
      addTearDown(() => server.close(force: true));

      final DioHandshakeRepository repository = DioHandshakeRepository(
        createMeloraDio(platformName: 'windows'),
      );
      final String baseUrl =
          'http://${server.address.address}:${server.port}';

      final HandshakeResult result = await repository.fetchHandshake(baseUrl);

      // Ni rastro de una segunda petición al destino de `Location`.
      expect(hitPaths, <String>['/api/v1/server']);
      expect(result.isSuccess, isFalse);
      expect(result.error!.code, kApiErrorCodeNetwork);
      expect(result.error!.status, 302);
    },
  );
}
