// M8 C1: tocar una pista del álbum del catálogo reproduce con el contexto
// `album` y el id de ese álbum (`m8-library.md` §2.3.1).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
      server: const ServerInfo(
        serverName: 'Melora',
        url: 'http://melora.test',
        productId: 'melora',
        apiVersion: 'v1',
        minimumClientVersion: '1.0.0',
        authenticationRequired: true,
        serverVersion: '1.4.0',
        serverFeatures: <String>[],
      ),
    );
  }
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name}: tocar una pista reproduce con el contexto '
        'del álbum', (WidgetTester tester) async {
      tester.view.physicalSize = shell == MeloraShell.desktop
          ? const Size(1440, 4000)
          : const Size(412, 4000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(shell),
            sessionControllerProvider.overrideWith(_SessionWithServer.new),
            playbackSchedulerProvider.overrideWithValue((_, _) {}),
      // Las filas leen el like del controlador, que al construirse pide el
      // resumen (M10 C4): sin doble usaría el Dio real.
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),

            catalogRepositoryProvider.overrideWithValue(
              FakeCatalogRepository(
                getAlbumHandler:
                    ({required String baseUrl, required String albumId}) async {
                      return AlbumDetailSuccess(
                        buildAlbumDetailResponse(
                          id: 'album-A',
                          availability: Availability.available,
                        ),
                      );
                    },
              ),
            ),
          ],
          child: MaterialApp(
            theme: shell == MeloraShell.desktop
                ? MeloraTheme.desktop()
                : MeloraTheme.mobile(),
            home: const CatalogAlbumScreen(albumId: 'album-A'),
          ),
        ),
      );
      for (int i = 0; i < 10; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      await tester.tap(find.text('Test Track'));
      await tester.pump();

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(CatalogAlbumScreen)),
      );
      expect(
        container.read(playbackControllerProvider).playbackContext,
        const PlaybackContext.album('album-A'),
      );
    });
  }
}
