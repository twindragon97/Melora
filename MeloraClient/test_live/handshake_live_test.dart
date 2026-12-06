/// Prueba de integración real: MeloraClient contra un MeloraServer levantado.
///
/// Todo lo demás del handshake se prueba con dobles, que es lo correcto para
/// una batería que debe correr sin infraestructura. Pero un doble solo
/// demuestra que el cliente hace lo que yo creo que hace el servidor; esta
/// prueba es la única que demuestra que **los dos contratos coinciden de
/// verdad**.
///
/// Vive en `test_live/`, fuera de `test/`, a propósito: `flutter test` no la recoge, así que la
/// batería normal sigue sin depender de que haya nada levantado y sin
/// omisiones que disimulen un entorno incompleto. Se ejecuta a mano:
///
///   flutter test test_live/handshake_live_test.dart
///
/// Con el stack de MeloraServer en marcha (`docker compose up -d` desde
/// `MeloraServer/`). Si el servidor no está, **falla**: no se omite. Una
/// prueba de integración que se salta sola cuando falta su dependencia es
/// exactamente la que no avisa el día que el contrato se rompe.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_response.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';

/// Se puede apuntar a otro servidor con
/// `--dart-define=MELORA_LIVE_SERVER_URL=http://192.168.1.50:8000`.
const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);

void main() {
  late HandshakeRepository repository;

  setUpAll(() {
    repository = DioHandshakeRepository(
      createMeloraDio(platformName: LayoutResolver.platformName()),
    );
  });

  test('el servidor real devuelve el handshake que fija ADR-0011 §5', () async {
    final HandshakeResult result = await repository.fetchHandshake(_serverUrl);

    expect(
      result.isSuccess,
      isTrue,
      reason:
          'No se pudo leer el handshake de $_serverUrl '
          '(code: ${result.error?.code}, status: ${result.error?.status}). '
          '¿Está levantado el stack de MeloraServer?',
    );

    final HandshakeResponse handshake = result.response!;
    expect(handshake.productId, 'melora');
    expect(handshake.apiVersion, 'v1');
    expect(handshake.authenticationRequired, isTrue);
    // Vacía mientras el servidor no tenga credenciales de Last.fm
    // configuradas: sin ellas no anuncia ninguna función opcional.
    expect(handshake.serverFeatures, isEmpty);
    // SemVer completa, no una cadena cualquiera.
    expect(handshake.minimumClientVersion, matches(RegExp(r'^\d+\.\d+\.\d+')));
  });

  test('un handshake real lleva la sesión a authRequired', () async {
    final ProviderContainer container = ProviderContainer();
    addTearDown(container.dispose);

    await container.read(sessionControllerProvider.notifier).connect(_serverUrl);

    final SessionState state = container.read(sessionControllerProvider);
    expect(
      state.phase,
      ConnectionPhase.authRequired,
      reason:
          'authentication_required es true en toda la v1 (D-25), así que un '
          'servidor sano debe dejar la sesión pidiendo credenciales.',
    );
  });

  test('una ruta que no existe llega como error de dominio, no como éxito', () async {
    // El contrato exige `problem+json` en toda respuesta >= 400 y que el
    // cliente decida por `code`. Si el servidor devolviera un error con otra
    // forma, esto lo detecta aquí y no en producción.
    final HandshakeResult result = await repository.fetchHandshake(
      '$_serverUrl/no-existe',
    );

    expect(result.isSuccess, isFalse);
    expect(result.error, isNotNull);
    expect(result.error!.code, isNotEmpty);
  });
}
