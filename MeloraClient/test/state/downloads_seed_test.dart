// Regresión: el catálogo marcaba a joel como solicitante de varias descargas
// (las listas enseñaban su progreso) pero su pantalla de descargas arrancaba
// vacía.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/download.dart';
import 'package:melora_client/mock/mock_catalog.dart' as mock_catalog;
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/downloads_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';

void main() {
  test('las descargas del usuario coinciden con las que el catálogo le '
      'atribuye', () async {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        downloadTickSchedulerProvider.overrideWithValue(
          (Duration interval, void Function() onTick) => () {},
        ),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
      ],
    );
    addTearDown(container.dispose);
    // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3).
    await container
        .read(sessionControllerProvider.notifier)
        .connect('https://melora.test');
    await container
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: 'joel',
          password: 'irrelevant-password',
          rememberDevice: false,
        );

    final Set<String> requested = <String>{
      for (final DownloadRequest request
          in container.read(downloadsControllerProvider).requests)
        request.trackId,
    };
    final Set<String> attributed = <String>{
      for (final MapEntry<String, Set<String>> entry
          in mock_catalog.requestersByTrackId.entries)
        if (entry.value.contains(mock_users.joel.id)) entry.key,
    };

    expect(requested, attributed);
    expect(requested, isNotEmpty);
  });

  test('sin sesión iniciada no hay ninguna descarga atribuida', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        downloadTickSchedulerProvider.overrideWithValue(
          (Duration interval, void Function() onTick) => () {},
        ),
      ],
    );
    addTearDown(container.dispose);

    expect(container.read(downloadsControllerProvider).requests, isEmpty);
  });
}
