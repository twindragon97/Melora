import 'api_error.dart';
import 'handshake_response.dart';

/// Resultado de dominio de [HandshakeRepository.fetchHandshake]: exactamente
/// uno de [response] o [error] no es nulo. Quien decide qué fase de conexión
/// resulta de esto es `SessionController`, no esta capa (ADR-0016 punto 3):
/// aquí solo se traduce HTTP a un resultado, sin decidir nada de negocio.
class HandshakeResult {
  const HandshakeResult.success(this.response) : error = null;

  const HandshakeResult.failure(this.error) : response = null;

  final HandshakeResponse? response;
  final ApiError? error;

  bool get isSuccess => response != null;
}
