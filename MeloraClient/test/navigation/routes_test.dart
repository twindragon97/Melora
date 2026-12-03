// Cada ruta de los dos shells construye su pantalla, también entrando por
// enlace directo con un id (`D-17`). Sin esto, una ruta rota solo se descubre
// pulsando en la app.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/features/album/album_screen.dart' as unified;
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/desktop_router.dart';
import 'package:melora_client/app/routing/mobile_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

import 'package:melora_client/data/api/playlists_repository.dart';
import '../support/album_page_json.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_playlists_repository.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;
import '../support/fake_auth_repository.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_library_saves_repository.dart';

/// Devuelve un artista de prueba con el mismo id que se pidió: así cualquier
/// ruta `/catalog/artist/:id` de la lista de abajo se resuelve sin tener que
/// mantener una tabla de ids válidos aparte.
Future<ArtistDetailResult> _echoArtist({
  required String baseUrl,
  required String artistId,
}) async {
  return ArtistDetailSuccess(
    ArtistDetailResponse(
      id: artistId,
      name: 'Test Artist',
      albums: const <AlbumSummaryResponse>[],
    ),
  );
}

/// Rutas comunes a los dos shells, con ids reales del mock.
const List<String> _sharedRoutes = <String>[
  Routes.home,
  Routes.search,
  Routes.library,
  Routes.libraryPlaylists,
  Routes.libraryAlbums,
  Routes.libraryArtists,
  Routes.libraryLiked,
  Routes.libraryHistory,
  Routes.downloads,
  Routes.settings,
  Routes.settingsLinkedAccountsLastFm,
  Routes.importSpotify,
  Routes.playlistNew,
  '/album/album-acdc-back-in-black',
  '/artist/artist-acdc',
  '/catalog/artist/artist-acdc',
  '/albums/al-1',
  '/playlist/playlist-custom-1',
  '/playlist/playlist-custom-1/edit',
  '/mix/mix-daily-1',
  '/downloads/pick/track-master-of-puppets',
  '/settings/profile',
  '/settings/account',
  '/settings/appearance',
  '/settings/notifications',
  '/settings/privacy',
  '/settings/help',
  '/settings/demo-states',
  '/admin/users',
  '/admin/queue',
  '/admin/storage',
  '/admin/providers',
];

/// Solo en móvil: el perfil y las pantallas completas de reproducción
/// (`D-20`: en escritorio el avatar lleva a Ajustes y el reproductor es el
/// panel derecho).
const List<String> _mobileOnlyRoutes = <String>[
  Routes.profile,
  Routes.player,
  Routes.queue,
];

/// Sin esto, el motor de pruebas mide el texto con su fuente cuadrada, mucho
/// más ancha que Plus Jakarta Sans, y las etiquetas parten en dos líneas.
Future<void> _loadFonts() async {
  final FontLoader jakarta = FontLoader('PlusJakartaSans');
  for (final FileSystemEntity file in Directory('assets/fonts').listSync()) {
    if (!file.path.endsWith('.ttf')) {
      continue;
    }
    final Uint8List bytes = File(file.path).readAsBytesSync();
    jakarta.addFont(Future<ByteData>.value(ByteData.view(bytes.buffer)));
  }
  await jakarta.load();
}

Future<ProviderContainer> _signedIn(MeloraShell shell) async {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      // Las filas leen el like del controlador, que al construirse pide el
      // resumen (M10 C4): sin doble usaría el Dio real.
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),

      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      ...quietDownloadRowsReader,
      realtimeChannelControllerProvider.overrideWith(
        StoppedRealtimeChannel.new,
      ),
      importSchedulerProvider.overrideWithValue((_, _) {}),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
      ),
      authRepositoryProvider.overrideWithValue(
        alwaysSucceedingAuthRepository(),
      ),
      // M4 paso 8: sin este doble, `signIn` enruta la escritura del refresh
      // token al canal real de `flutter_secure_storage`, que en
      // `testWidgets` sin mock no falla rápido y deja el spinner de sesión
      // girando para siempre.
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      playlistViewSortStoreProvider.overrideWithValue(
        FakePlaylistViewSortStore(),
      ),
      likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
      savedAlbumsViewStoreProvider.overrideWithValue(
        FakeSavedAlbumsViewStore(),
      ),
      followedArtistsViewStoreProvider.overrideWithValue(
        FakeFollowedArtistsViewStore(),
      ),
      playlistsRepositoryProvider.overrideWithValue(
        FakePlaylistsRepository(
          seed: <PlaylistSummary>[
            FakePlaylistsRepository.summary('playlist-custom-1'),
          ],
        ),
      ),
      // M6: las tres rutas de catálogo piden datos al montar. Sin este
      // doble, `/catalog/...` dispararía una petición HTTP real contra
      // `https://melora.test`, que ni existe.
      catalogRepositoryProvider.overrideWithValue(
        FakeCatalogRepository(getArtistHandler: _echoArtist),
      ),
      // Vista única de álbum: `/albums/:ref` pide la página al montar.
      albumRepositoryProvider.overrideWithValue(
        FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
          'al-1': ExternalPageSuccess<AlbumPage>(
            AlbumPage.fromJson(albumPageJson()),
          ),
        }),
      ),
    ],
  );
  // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3).
  await container
      .read(sessionControllerProvider.notifier)
      .connect('https://melora.test');
  await container
      .read(sessionControllerProvider.notifier)
      .signIn(
        username: 'joel',
        password: 'irrelevant-password',
        rememberDevice: true,
      );
  return container;
}

Future<GoRouter> _pumpRoute(
  WidgetTester tester,
  MeloraShell shell,
  String location,
) async {
  final bool desktop = shell == MeloraShell.desktop;
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = desktop
      ? const Size(1440, 900)
      : const Size(412, 915);
  addTearDown(tester.view.reset);

  final ProviderContainer container = await _signedIn(shell);
  addTearDown(container.dispose);
  final GoRouter router = desktop ? buildDesktopRouter() : buildMobileRouter();
  addTearDown(router.dispose);

  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: desktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump(const Duration(seconds: 3));
  router.go(location);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
  return router;
}

void main() {
  setUpAll(_loadFonts);

  test('Routes.albumPage codifica la ref ytm: como un solo segmento', () {
    expect(Routes.albumPage('ytm:MPREb_x'), '/albums/ytm%3AMPREb_x');
    expect(Routes.albumPageFromBrowseId('MPREb_x'), '/albums/ytm%3AMPREb_x');
    expect(Routes.albumPage('al-1'), '/albums/al-1');
  });

  // M30 idioma: la pasada en español mide los desbordes de diseño (el español
  // ocupa más). La batería corre en inglés por omisión (ADR-0045, decisión 4).
  for (final AppLocale locale in AppLocale.values) {
  for (final MeloraShell shell in MeloraShell.values) {
    final List<String> routes = <String>[
      ..._sharedRoutes,
      if (shell == MeloraShell.mobile) ..._mobileOnlyRoutes,
    ];
    group('${shell.name} (${locale.name}): todas las rutas construyen su '
        'pantalla', () {
      setUp(() => AppCatalog.activate(locale));
      tearDown(() {
        AppCatalog.activate(AppLocale.english);
        AppCatalog.replaceSpanish(spanishTable);
      });
      for (final String location in routes) {
        testWidgets(location, (WidgetTester tester) async {
          final GoRouter router = await _pumpRoute(tester, shell, location);
          expect(tester.takeException(), isNull);
          // La sesión está iniciada, así que nada debe redirigir fuera.
          expect(
            router.routerDelegate.currentConfiguration.uri.toString(),
            location,
          );
          // Una pantalla de "no se encuentra" también se construye sin
          // errores: sin esto, una ruta capturada por otra pasaría por buena.
          for (final String notFound in <String>[
            AppStrings.albumNotFound,
            AppStrings.artistNotFound,
            AppStrings.mixNotFound,
            AppStrings.playlistNotFound,
          ]) {
            expect(find.text(notFound), findsNothing, reason: location);
          }
          // Desmontar con el contenedor aún vivo: Downloads escribe su
          // visibilidad al irse y deja un temporizador del planificador.
          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pump(const Duration(milliseconds: 1));
        });
      }
    });
  }
  }

  testWidgets('escritorio: /profile no existe (D-20)', (
    WidgetTester tester,
  ) async {
    await _pumpRoute(tester, MeloraShell.desktop, Routes.profile);
    // go_router enseña su pantalla de error, no una pantalla de perfil.
    expect(find.textContaining('no route', findRichText: true), findsWidgets);
  });

  // D-189: el índice «Catalogue» se retira en M10, pero las páginas reales de
  // artista y álbum del catálogo siguen siendo ruta.
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}: Catalogue retirado (D-189)', () {
      testWidgets('/catalog ya no es una ruta', (WidgetTester tester) async {
        final GoRouter router = await _pumpRoute(tester, shell, '/catalog');
        // go_router enseña su pantalla de error, no un índice de catálogo.
        expect(router.routerDelegate.currentConfiguration.isError, isTrue);
        expect(
          find.textContaining('no route', findRichText: true),
          findsWidgets,
        );
      });

      testWidgets('/catalog/artist/:id abre la página real del artista', (
        WidgetTester tester,
      ) async {
        await _pumpRoute(tester, shell, Routes.catalogArtist('artist-acdc'));
        expect(find.byType(CatalogArtistScreen), findsOneWidget);
      });

      testWidgets('/albums/:ref abre la vista única del álbum', (
        WidgetTester tester,
      ) async {
        await _pumpRoute(tester, shell, Routes.albumPage('al-1'));
        expect(find.byType(unified.AlbumScreen), findsOneWidget);
      });
    });
  }
}
