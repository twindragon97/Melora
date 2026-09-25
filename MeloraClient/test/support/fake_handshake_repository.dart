// Doble de transporte para pruebas de `SessionController` y `ConnectScreen`
// (M2): implementa `HandshakeRepository` sin tocar la red, así que estas
// pruebas no dependen de que haya un servidor levantado.

import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_response.dart';
import 'package:melora_client/data/api/handshake_result.dart';

class FakeHandshakeRepository implements HandshakeRepository {
  FakeHandshakeRepository(this._handler);

  final Future<HandshakeResult> Function(String baseUrl) _handler;

  @override
  Future<HandshakeResult> fetchHandshake(String baseUrl) => _handler(baseUrl);
}

/// Handshake válido por defecto (200, `product_id` correcto, versión al día,
/// `api_version` soportada). Cada campo se puede desviar para provocar una
/// fila concreta de la tabla de `m2-handshake.md` §3.2.
HandshakeResponse buildHandshakeResponse({
  String productId = kMeloraProductId,
  String apiVersion = 'v1',
  String minimumClientVersion = '0.1.0',
  String serverName = 'Test server',
  bool authenticationRequired = true,
  List<String> serverFeatures = const <String>[],
}) {
  return HandshakeResponse(
    productId: productId,
    apiVersion: apiVersion,
    minimumClientVersion: minimumClientVersion,
    serverName: serverName,
    authenticationRequired: authenticationRequired,
    serverFeatures: serverFeatures,
  );
}

/// Handshake que siempre resuelve en `authRequired`, para pruebas que solo
/// necesitan que `SessionController.signIn` tenga un `server` real antes de
/// autenticar (B1, revisión M3: `signIn` ya no cae a un host fijo cuando no
/// hay servidor conectado, así que estas pruebas deben pasar por `connect`
/// primero).
Future<HandshakeResult> alwaysSucceedingHandshakeHandler(String baseUrl) async {
  return HandshakeResult.success(buildHandshakeResponse());
}
