// B7 (revisión M2 de seguridad): `DioHandshakeRepository._dio.get` no tenía
// tope de tamaño. `dio` bufferiza el cuerpo entero y lo decodifica como JSON
// antes de que nadie lo mire, y `kHandshakeTimeout` no acota nada frente a un
// servidor rápido o en red local. Un handshake legítimo son cientos de
// bytes; esta prueba sirve un cuerpo muchísimo más grande que
// `kMaxHandshakeResponseBytes` desde un `HttpServer` real en loopback (no un
// `HttpClientAdapter` fingido: hace falta que el cuerpo llegue en varios
// trozos de verdad para que `onReceiveProgress` tenga ocasión de cortar
// antes de que termine la descarga) y comprueba que la conexión se corta en
// vez de esperar a bufferizarlo entero.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/api_error.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';

void main() {
  test(
    'un cuerpo del handshake muchísimo más grande que el límite se corta, '
    'no se bufferiza entero',
    () async {
      // Muy por encima de kMaxHandshakeResponseBytes (64 KiB) y de "cientos
      // de bytes" de un handshake real.
      const int hostileBodySize = 8 * 1024 * 1024;
      int bytesSentByServer = 0;

      final HttpServer server = await HttpServer.bind(
        InternetAddress.loopbackIPv4,
        0,
      );
      server.listen((HttpRequest request) async {
        request.response.statusCode = 200;
        request.response.headers.contentType = ContentType.json;
        // Trozos pequeños a propósito: fuerza varias entregas al stream de
        // `dio`, para que `onReceiveProgress` se dispare varias veces en vez
        // de una sola con el cuerpo entero ya en memoria del lado servidor.
        const int chunkSize = 4096;
        final List<int> chunk = List<int>.filled(chunkSize, 0x20); // espacios
        try {
          for (
            int sent = 0;
            sent < hostileBodySize;
            sent += chunk.length
          ) {
            request.response.add(chunk);
            bytesSentByServer += chunk.length;
            await request.response.flush();
          }
          await request.response.close();
        } catch (_) {
          // El cliente corta la conexión a media descarga: exactamente lo
          // que esta prueba quiere demostrar, no un fallo del servidor de
          // prueba.
        }
      });
      addTearDown(() => server.close(force: true));

      final DioHandshakeRepository repository = DioHandshakeRepository(
        createMeloraDio(platformName: 'windows'),
      );
      final String baseUrl =
          'http://${server.address.address}:${server.port}';

      final HandshakeResult result = await repository.fetchHandshake(baseUrl);

      expect(result.isSuccess, isFalse);
      expect(result.error!.code, kApiErrorCodeNetwork);
      // La demostración real de "se corta": el servidor no llegó a mandar
      // el cuerpo hostil completo antes de que el cliente cancelara.
      expect(bytesSentByServer, lessThan(hostileBodySize));
    },
  );
}
