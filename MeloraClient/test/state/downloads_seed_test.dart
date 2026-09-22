// Regresión: el catálogo marcaba a joel como solicitante de varias descargas
// (las listas enseñaban su progreso) pero su pantalla de descargas arrancaba
// vacía.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/download.dart';
import 'package:melora_client/mock/mock_catalog.dart' as mock_catalog;
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/downloads_controller.dart';

void main() {
  test('las descargas del usuario coinciden con las que el catálogo le '
      'atribuye', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        downloadTickSchedulerProvider.overrideWithValue(
          (Duration interval, void Function() onTick) => () {},
        ),
      ],
    );
    addTearDown(container.dispose);

    final Set<String> requested = <String>{
      for (final DownloadRequest request
          in container.read(downloadsControllerProvider).requests)
        request.trackId,
    };
    final Set<String> attributed = <String>{
      for (final MapEntry<String, Set<String>> entry
          in mock_catalog.requestersByTrackId.entries)
        if (entry.value.contains(mock_users.mockUsername)) entry.key,
    };

    expect(requested, attributed);
    expect(requested, isNotEmpty);
  });
}
