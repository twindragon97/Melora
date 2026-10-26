// M27 CW3 (m27-artwork §3.5, §8): carátulas reales en la cola, el reproductor,
// el mini-player y la barra de reproducción de escritorio. La carátula sale de
// la pista que ya tiene la cola o el estado de reproducción (`Track.artworkId`),
// sin payload nuevo. Sin carátula en el almacén quedan las iniciales.

import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/mobile_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/artwork_bytes_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/player/player_screen.dart';
import 'package:melora_client/features/player/queue_screen.dart';
import 'package:melora_client/features/shell/desktop_playback_bar.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/artwork_provider.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/fake_token_store.dart';
import '../support/quiet_downloads_sync.dart';

const String _artA = '11111111-2222-3333-4444-5555555555a1';
const String _artB = '11111111-2222-3333-4444-5555555555b2';

const List<ArtworkProfile> _ladder = <ArtworkProfile>[
  ArtworkProfile(name: 'p1', maxPx: 192),
  ArtworkProfile(name: 'p2', maxPx: 320),
  ArtworkProfile(name: 'p3', maxPx: 480),
  ArtworkProfile(name: 'p4', maxPx: 720),
  ArtworkProfile(name: 'p5', maxPx: 1200),
];

Track _track(String id, String artworkId) => Track(
  id: id,
  title: 'Title $id',
  artistId: 'artist-$id',
  artistName: 'Artist $id',
  albumId: 'album-$id',
  albumName: 'Album $id',
  duration: const Duration(minutes: 3),
  artworkId: artworkId,
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
);

final Track _trackA = _track('server-a', _artA);
final Track _trackB = _track('server-b', _artB);

/// Una pista cuya carátula el almacén no conoce: queda en iniciales.
final Track _trackWithoutArtwork = _track(
  'server-c',
  '11111111-2222-3333-4444-5555555555c3',
);

class _RecordingLoader implements ArtworkLoader {
  final List<String> requestedProfiles = <String>[];

  @override
  Future<ArtworkLoadResult> load(String artworkId, String profile) {
    requestedProfiles.add(profile);
    // Nunca termina: basta con saber qué perfil se pidió.
    return Completer<ArtworkLoadResult>().future;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

ServerArtwork _available(String id) => ServerArtwork(
  artworkId: id,
  state: ServerArtworkState.available,
  blurhash: 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  urlTemplate: 'http://x/artwork/$id/{profile}',
);

Finder _serverCover(String id) => find.byWidgetPredicate(
  (Widget w) => w is ArtworkImage && w.artwork == null && w.artworkId == id,
);

List<Override> _baseOverrides(_RecordingLoader loader) => [
  playbackSchedulerProvider.overrideWithValue((_, _) {}),
  toastSchedulerProvider.overrideWithValue((_, _) {}),
  artworkLoaderProvider.overrideWithValue(loader),
  artworkProfilesProvider.overrideWithValue(_ladder),
];

ProviderContainer _container(
  _RecordingLoader loader, {
  List<Override> extra = const <Override>[],
}) {
  final ProviderContainer container = ProviderContainer(
    overrides: [..._baseOverrides(loader), ...extra],
  );
  addTearDown(container.dispose);
  final ArtworkStore store = container.read(artworkStoreProvider.notifier);
  store.merge(_available(_artA));
  store.merge(_available(_artB));
  return container;
}

void _setView(WidgetTester tester, Size logical, double dpr) {
  tester.view.devicePixelRatio = dpr;
  tester.view.physicalSize = logical * dpr;
  addTearDown(tester.view.reset);
}

Future<void> _loadFonts() async {
  final FontLoader jakarta = FontLoader('PlusJakartaSans');
  for (final FileSystemEntity file in Directory('assets/fonts').listSync()) {
    if (!file.path.endsWith('.ttf')) continue;
    final Uint8List bytes = File(file.path).readAsBytesSync();
    jakarta.addFont(Future<ByteData>.value(ByteData.view(bytes.buffer)));
  }
  await jakarta.load();
}

void main() {
  setUpAll(_loadFonts);

  group('cola móvil', () {
    testWidgets('la pista que suena y las siguientes pintan .server', (
      WidgetTester tester,
    ) async {
      _setView(tester, const Size(412, 915), 1);
      final ProviderContainer container = _container(_RecordingLoader());
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>[_trackA.id, _trackB.id],
            tracksByTrackId: <String, Track>{
              _trackA.id: _trackA,
              _trackB.id: _trackB,
            },
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackA.id, track: _trackA);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const QueueScreen(),
          ),
        ),
      );
      await tester.pump();

      expect(tester.takeException(), isNull);
      expect(_serverCover(_artA), findsOneWidget);
      expect(_serverCover(_artB), findsOneWidget);
    });

    testWidgets('sin carátula en el almacén quedan las iniciales', (
      WidgetTester tester,
    ) async {
      _setView(tester, const Size(412, 915), 1);
      final ProviderContainer container = _container(_RecordingLoader());
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>[_trackA.id, _trackWithoutArtwork.id],
            tracksByTrackId: <String, Track>{
              _trackA.id: _trackA,
              _trackWithoutArtwork.id: _trackWithoutArtwork,
            },
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackA.id, track: _trackA);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const QueueScreen(),
          ),
        ),
      );
      await tester.pump();

      final Finder cover = _serverCover(_trackWithoutArtwork.artworkId!);
      expect(cover, findsOneWidget);
      expect(
        find.descendant(of: cover, matching: find.byType(Text)),
        findsOneWidget,
      );
      expect(
        find.descendant(of: cover, matching: find.byKey(blurhashLayerKey)),
        findsNothing,
      );
    });
  });

  group('reproductor móvil', () {
    Future<ProviderContainer> pumpPlayer(
      WidgetTester tester,
      _RecordingLoader loader, {
      required Size logical,
      required double dpr,
    }) async {
      _setView(tester, logical, dpr);
      FakeSignedInSession.userId = 'user-a';
      final ProviderContainer container = _container(
        loader,
        extra: [
          ...quietDownloadsSync,
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          librarySavesRepositoryProvider.overrideWithValue(
            FakeLibrarySavesRepository(),
          ),
          downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
          serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
          listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        ],
      );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackA.id, track: _trackA);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const PlayerScreen(),
          ),
        ),
      );
      await tester.pump();
      return container;
    }

    testWidgets(
      'en tableta mantiene el tope de C8 y pide el perfil mayor (p5)',
      (WidgetTester tester) async {
        final _RecordingLoader loader = _RecordingLoader();
        await pumpPlayer(
          tester,
          loader,
          logical: const Size(1024, 1366),
          dpr: 2,
        );

        expect(tester.getSize(_serverCover(_artA)), const Size(600, 600));
        expect(loader.requestedProfiles, isNotEmpty);
        expect(loader.requestedProfiles.toSet(), <String>{'p5'});
      },
    );

    testWidgets('cambiar de pista cambia el artworkId de la portada', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await pumpPlayer(
        tester,
        _RecordingLoader(),
        logical: const Size(412, 915),
        dpr: 2,
      );
      expect(_serverCover(_artA), findsOneWidget);
      expect(_serverCover(_artB), findsNothing);

      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackB.id, track: _trackB);
      await tester.pump();

      expect(_serverCover(_artA), findsNothing);
      expect(_serverCover(_artB), findsOneWidget);
    });
  });

  group('barra de reproducción de escritorio', () {
    Future<void> pumpBar(
      WidgetTester tester,
      ProviderContainer container,
    ) async {
      _setView(tester, const Size(1000, 800), 1);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: Scaffold(
              body: SizedBox(
                width: 1000,
                child: DesktopPlaybackBar(
                  queuePanelOpen: false,
                  onToggleQueuePanel: () {},
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pump();
    }

    testWidgets('pinta .server con la carátula de la pista que suena', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _container(_RecordingLoader());
      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackA.id, track: _trackA);
      await pumpBar(tester, container);

      expect(tester.takeException(), isNull);
      expect(_serverCover(_artA), findsOneWidget);
    });

    testWidgets('sin carátula en el almacén quedan las iniciales', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _container(_RecordingLoader());
      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackWithoutArtwork.id, track: _trackWithoutArtwork);
      await pumpBar(tester, container);

      final Finder cover = _serverCover(_trackWithoutArtwork.artworkId!);
      expect(cover, findsOneWidget);
      expect(
        find.descendant(of: cover, matching: find.byType(Text)),
        findsOneWidget,
      );
    });
  });

  group('mini-player móvil', () {
    Future<ProviderContainer> signedIn(_RecordingLoader loader) async {
      final ProviderContainer container = _container(
        loader,
        extra: [
          ...quietDownloadsSync,
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          librarySavesRepositoryProvider.overrideWithValue(
            FakeLibrarySavesRepository(),
          ),
          downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
          serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
          handshakeRepositoryProvider.overrideWithValue(
            FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
          ),
          authRepositoryProvider.overrideWithValue(
            alwaysSucceedingAuthRepository(),
          ),
          tokenStoreProvider.overrideWithValue(FakeTokenStore()),
          listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        ],
      );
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

    Future<void> pumpHome(
      WidgetTester tester,
      ProviderContainer container,
    ) async {
      _setView(tester, const Size(412, 915), 1);
      final GoRouter router = buildMobileRouter();
      addTearDown(router.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp.router(
            theme: MeloraTheme.mobile(),
            routerConfig: router,
          ),
        ),
      );
      await tester.pump(const Duration(seconds: 1));
      router.go(Routes.home);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    testWidgets('pinta .server con la carátula de la pista que suena', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await signedIn(_RecordingLoader());
      await pumpHome(tester, container);

      container
          .read(playbackControllerProvider.notifier)
          .playTrack(_trackA.id, track: _trackA);
      await tester.pump();

      expect(tester.takeException(), isNull);
      expect(find.text(_trackA.title), findsOneWidget);
      expect(_serverCover(_artA), findsOneWidget);
      expect(tester.getSize(_serverCover(_artA)), const Size(42, 42));
    });
  });
}
