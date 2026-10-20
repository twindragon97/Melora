// M10 C9: «Follow» / «Following» real en la página de artista del catálogo,
// en las dos shells (`m10-saves.md` §2.2.5, D-99 levantado).
//
// El botón sólo existe si la página trae `follow_artist`; su estado es
// `followedArtistOverrides[id] ?? user_state.is_followed`; tocarlo escribe por el
// repositorio de guardados y, si falla, vuelve atrás y avisa.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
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
  _AuthenticatedSession([this.permissions = const <Permission>{}]);

  final Set<Permission> permissions;

  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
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
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const <Session>[],
  );
}

Future<ProviderContainer> _pumpArtist(
  WidgetTester tester, {
  required MeloraShell shell,
  required FakeLibrarySavesRepository saves,
  required bool canFollowArtist,
  bool isFollowed = false,
  Set<Permission> permissions = const <Permission>{},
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
        sessionControllerProvider.overrideWith(
          () => _AuthenticatedSession(permissions),
        ),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(saves),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getArtistHandler:
                ({required String baseUrl, required String artistId}) async {
                  return ArtistDetailSuccess(
                    ArtistDetailResponse(
                      id: 'artist-A',
                      name: 'Test Artist',
                      albums: const <AlbumSummaryResponse>[],
                      canFollowArtist: canFollowArtist,
                      isFollowed: isFollowed,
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
        home: const CatalogArtistScreen(artistId: 'artist-A'),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(
    tester.element(find.byType(CatalogArtistScreen)),
  );
}

/// El botón por su etiqueta: en móvil es el `Tooltip` del botón cuadrado, en
/// escritorio el texto del botón con etiqueta.
Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {

      testWidgets('la página de artista no tiene Download all aunque haya '
          'downloads.request (D-221)', (WidgetTester tester) async {
        await _pumpArtist(
          tester,
          shell: shell,
          saves: FakeLibrarySavesRepository(),
          canFollowArtist: true,
          permissions: const <Permission>{Permission.downloadsRequest},
        );

        expect(find.text('Test Artist'), findsWidgets);
        expect(_button(shell, AppStrings.albumDownloadAll), findsNothing);
        expect(find.byIcon(Icons.download_rounded), findsNothing);
      });
      testWidgets('sin `follow_artist` el botón no aparece', (
        WidgetTester tester,
      ) async {
        await _pumpArtist(
          tester,
          shell: shell,
          saves: FakeLibrarySavesRepository(),
          canFollowArtist: false,
        );

        expect(find.text('Test Artist'), findsWidgets);
        expect(_button(shell, AppStrings.artistFollow), findsNothing);
        expect(_button(shell, AppStrings.artistFollowingState), findsNothing);
      });

      testWidgets('con `follow_artist`: «Follow» llama al repositorio y pasa a '
          '«Following»', (WidgetTester tester) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        await _pumpArtist(
          tester,
          shell: shell,
          saves: saves,
          canFollowArtist: true,
        );

        expect(_button(shell, AppStrings.artistFollow), findsOneWidget);
        expect(_button(shell, AppStrings.artistFollowingState), findsNothing);

        await tester.tap(_button(shell, AppStrings.artistFollow));
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('followArtist:artist-A'));
        expect(_button(shell, AppStrings.artistFollowingState), findsOneWidget);
        expect(_button(shell, AppStrings.artistFollow), findsNothing);
      });

      testWidgets('`is_followed: true` pinta «Following» y tocarlo lo quita', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository(
          savedAlbumIds: <String>{'album-A'},
        );
        await _pumpArtist(
          tester,
          shell: shell,
          saves: saves,
          canFollowArtist: true,
          isFollowed: true,
        );

        expect(_button(shell, AppStrings.artistFollowingState), findsOneWidget);

        await tester.tap(_button(shell, AppStrings.artistFollowingState));
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('unfollowArtist:artist-A'));
        expect(_button(shell, AppStrings.artistFollow), findsOneWidget);
      });

      testWidgets('si la escritura falla vuelve a «Follow» y avisa', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        final ProviderContainer container = await _pumpArtist(
          tester,
          shell: shell,
          saves: saves,
          canFollowArtist: true,
        );
        saves.failWith = LibrarySavesErrorCode.unexpected;

        await tester.tap(_button(shell, AppStrings.artistFollow));
        await tester.pump();
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('followArtist:artist-A'));
        expect(_button(shell, AppStrings.artistFollow), findsOneWidget);
        expect(_button(shell, AppStrings.artistFollowingState), findsNothing);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.libraryUpdateFailed,
        );
      });
    });
  }
}
