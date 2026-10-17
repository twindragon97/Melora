// M10 C8: «Save» / «Saved» real en la página de álbum del catálogo, en las
// dos shells (`m10-saves.md` §2.2.5, D-99 levantado).
//
// El botón sólo existe si la página trae `save_album`; su estado es
// `savedAlbumOverrides[id] ?? user_state.is_saved`; tocarlo escribe por el
// repositorio de guardados y, si falla, vuelve atrás y avisa.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';

class _AuthenticatedSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

Future<ProviderContainer> _pumpAlbum(
  WidgetTester tester, {
  required MeloraShell shell,
  required FakeLibrarySavesRepository saves,
  required bool canSaveAlbum,
  bool isSaved = false,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final ManualPollScheduler scheduler = ManualPollScheduler();
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(saves),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async {
                  return AlbumDetailSuccess(
                    buildAlbumDetailResponse(
                      id: 'album-A',
                      availability: Availability.available,
                      canSaveAlbum: canSaveAlbum,
                      isSaved: isSaved,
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
  return ProviderScope.containerOf(
    tester.element(find.byType(CatalogAlbumScreen)),
  );
}

/// El botón por su etiqueta: en móvil es el `Tooltip` del botón cuadrado, en
/// escritorio el texto del botón con etiqueta.
Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('sin `save_album` el botón no aparece', (
        WidgetTester tester,
      ) async {
        await _pumpAlbum(
          tester,
          shell: shell,
          saves: FakeLibrarySavesRepository(),
          canSaveAlbum: false,
        );

        expect(find.text('Test Track'), findsOneWidget);
        expect(_button(shell, AppStrings.albumSaveShort), findsNothing);
        expect(_button(shell, AppStrings.albumSavedState), findsNothing);
      });

      testWidgets('con `save_album`: «Save» llama al repositorio y pasa a '
          '«Saved»', (WidgetTester tester) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        await _pumpAlbum(
          tester,
          shell: shell,
          saves: saves,
          canSaveAlbum: true,
        );

        expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
        expect(_button(shell, AppStrings.albumSavedState), findsNothing);

        await tester.tap(_button(shell, AppStrings.albumSaveShort));
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('saveAlbum:album-A'));
        expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);
        expect(_button(shell, AppStrings.albumSaveShort), findsNothing);
      });

      testWidgets('`is_saved: true` pinta «Saved» y tocarlo lo quita', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository(
          savedAlbumIds: <String>{'album-A'},
        );
        await _pumpAlbum(
          tester,
          shell: shell,
          saves: saves,
          canSaveAlbum: true,
          isSaved: true,
        );

        expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);

        await tester.tap(_button(shell, AppStrings.albumSavedState));
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('unsaveAlbum:album-A'));
        expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
      });

      testWidgets('si la escritura falla vuelve a «Save» y avisa', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        final ProviderContainer container = await _pumpAlbum(
          tester,
          shell: shell,
          saves: saves,
          canSaveAlbum: true,
        );
        saves.failWith = LibrarySavesErrorCode.unexpected;

        await tester.tap(_button(shell, AppStrings.albumSaveShort));
        await tester.pump();
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('saveAlbum:album-A'));
        expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
        expect(_button(shell, AppStrings.albumSavedState), findsNothing);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.libraryUpdateFailed,
        );
      });
    });
  }
}
