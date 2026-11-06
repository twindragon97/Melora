// M23c C7: «Go to radio» en la página de artista y en la de álbum. Sólo
// catálogo (D-323): el álbum `ytm:` en vivo no lo ofrece, y el artista externo
// no llega a esta pantalla (se redirige a su página viva).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/album_detail_fixture.dart';
import '../../support/album_screen_harness.dart';
import '../../support/fake_album_repository.dart';
import '../../support/fake_catalog_repository.dart';
import '../../support/fake_library_saves_repository.dart';
import '../../support/fake_liked_view_sort_store.dart';
import '../../support/fake_record_store.dart';
import '../../support/ytm_album_fixture.dart';

const String _mixSentinel = 'PANTALLA DE MIX';

class RadioRepositoryDouble implements MixesRepository {
  final List<(RadioEntryKind, String)> requests = <(RadioEntryKind, String)>[];

  @override
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  }) async {
    requests.add((entryKind, entryId));
    return MixesSuccess<MixSummary>(
      MixSummary(
        id: 'radio-1',
        kind: MixKind.radio,
        slot: 1,
        generatedAt: DateTime.utc(2026, 11, 5),
        itemCount: 0,
        artistNames: const <String>[],
        origin: MixOrigin.onDemand,
        isFilling: true,
      ),
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  RadioRepositoryDouble radio,
  Widget screen, {
  required List<Override> overrides,
}) async {
  sizeViewFor(tester, shell);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => Scaffold(body: screen),
      ),
      GoRoute(
        path: '/mix/:id',
        builder: (_, GoRouterState state) =>
            Text('$_mixSentinel ${state.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(AlbumSessionWithServer.new),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        mixesRepositoryProvider.overrideWithValue(radio),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        ...overrides,
      ],
      child: MaterialApp.router(theme: themeFor(shell), routerConfig: router),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _pumpArtist(
  WidgetTester tester,
  MeloraShell shell,
  RadioRepositoryDouble radio,
) => _pump(
  tester,
  shell,
  radio,
  const CatalogArtistScreen(artistId: 'artist-A'),
  overrides: [
    catalogRepositoryProvider.overrideWithValue(
      FakeCatalogRepository(
        getArtistHandler:
            ({required String baseUrl, required String artistId}) async =>
                const ArtistDetailSuccess(
                  ArtistDetailResponse(
                    id: 'artist-A',
                    name: 'Test Artist',
                    albums: <AlbumSummaryResponse>[],
                    canFollowArtist: false,
                    isFollowed: false,
                  ),
                ),
      ),
    ),
  ],
);

Future<void> _pumpAlbum(
  WidgetTester tester,
  MeloraShell shell,
  RadioRepositoryDouble radio,
  FakeAlbumRepository albums,
  String albumRef,
) => _pump(
  tester,
  shell,
  radio,
  AlbumScreen(albumRef: albumRef),
  overrides: [albumRepositoryProvider.overrideWithValue(albums)],
);

/// El botón «…» de la cabecera: en escritorio lleva su etiqueta, en móvil sólo
/// tooltip y semántica.
Finder _moreButton(MeloraShell shell) => shell == MeloraShell.desktop
    ? find.text(AppStrings.heroMoreOptions)
    : find.byTooltip(AppStrings.heroMoreOptions);

/// «Go to radio» visible como botón de la cabecera (lo que quitó D-324) o como
/// fila del menú: en móvil el botón sólo tenía tooltip.
Finder _radioButtonTooltip() => find.byTooltip(AppStrings.actionGoToRadio);

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
  await tester.pump(const Duration(milliseconds: 500));
}

Future<void> _openMenu(WidgetTester tester, MeloraShell shell) async {
  await tester.tap(_moreButton(shell));
  await _settle(tester);
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('artista de catálogo: pedirla manda (artist, id) y navega', (
        WidgetTester tester,
      ) async {
        final RadioRepositoryDouble radio = RadioRepositoryDouble();
        await _pumpArtist(tester, shell, radio);

        // Sin menú abierto no hay «Go to radio» en la cabecera.
        expect(find.text(AppStrings.actionGoToRadio), findsNothing);
        expect(_radioButtonTooltip(), findsNothing);
        await _openMenu(tester, shell);
        expect(find.text(AppStrings.actionGoToRadio), findsOneWidget);
        await tester.tap(find.text(AppStrings.actionGoToRadio));
        await _settle(tester);

        expect(radio.requests, <(RadioEntryKind, String)>[
          (RadioEntryKind.artist, 'artist-A'),
        ]);
        expect(find.text('$_mixSentinel radio-1'), findsOneWidget);
      });

      testWidgets('álbum de catálogo: pedirla manda (album, id) y navega', (
        WidgetTester tester,
      ) async {
        final RadioRepositoryDouble radio = RadioRepositoryDouble();
        await _pumpAlbum(
          tester,
          shell,
          radio,
          fakeAlbumDetail(id: 'album-1'),
          'album-1',
        );

        expect(find.text(AppStrings.actionGoToRadio), findsNothing);
        expect(_radioButtonTooltip(), findsNothing);
        await _openMenu(tester, shell);
        expect(find.text(AppStrings.actionGoToRadio), findsOneWidget);
        await tester.tap(find.text(AppStrings.actionGoToRadio));
        await _settle(tester);

        expect(radio.requests, <(RadioEntryKind, String)>[
          (RadioEntryKind.album, 'album-1'),
        ]);
        expect(find.text('$_mixSentinel radio-1'), findsOneWidget);
      });

      // El servidor da ref `ytm:` a todo álbum con browse_id, aunque también
      // tenga id de catálogo: el menú depende del id, no de la ref.
      testWidgets('álbum ytm: con id de catálogo la ofrece y siembra con él', (
        WidgetTester tester,
      ) async {
        final RadioRepositoryDouble radio = RadioRepositoryDouble();
        await _pumpAlbum(
          tester,
          shell,
          radio,
          fakeYtmAlbum(
            browseId: 'MPREb_abc',
            albumId: 'album-cat-9',
            items: <Map<String, dynamic>>[],
          ),
          ytmAlbumRef('MPREb_abc'),
        );

        await _openMenu(tester, shell);
        expect(find.text(AppStrings.actionGoToRadio), findsOneWidget);
        await tester.tap(find.text(AppStrings.actionGoToRadio));
        await _settle(tester);

        expect(radio.requests, <(RadioEntryKind, String)>[
          (RadioEntryKind.album, 'album-cat-9'),
        ]);
      });

      // Decisión: el menú «…» solo existe si tiene alguna acción, así que un
      // álbum `ytm:` sin id de catálogo no pinta el botón.
      testWidgets('álbum externo (ytm:) sin id de catálogo no la ofrece', (
        WidgetTester tester,
      ) async {
        final RadioRepositoryDouble radio = RadioRepositoryDouble();
        await _pumpAlbum(
          tester,
          shell,
          radio,
          fakeYtmAlbum(browseId: 'MPREb_abc', items: <Map<String, dynamic>>[]),
          ytmAlbumRef('MPREb_abc'),
        );

        expect(find.text('Live Album'), findsWidgets);
        expect(_moreButton(shell), findsNothing);
        expect(find.text(AppStrings.actionGoToRadio), findsNothing);
        expect(_radioButtonTooltip(), findsNothing);
      });
    });
  }
}
