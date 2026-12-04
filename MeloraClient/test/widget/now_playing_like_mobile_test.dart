// M10 C3 (T1): el corazón del mini-reproductor y del reproductor completo
// escribe en el servidor por `LibrarySavesController`, no en el estado de
// atrezo de `LibraryController`. Con una pista real el `PUT` tiene que llegar
// al repositorio; antes de C3 el toque sólo cambiaba un conjunto en memoria.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/mobile_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/player/player_screen.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/quiet_downloads_sync.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';

const Track _realTrack = Track(
  id: 'server-track-1',
  title: 'Server Only Song',
  artistId: 'server-artist-1',
  artistName: 'Server Artist',
  albumId: 'server-album-1',
  albumName: 'Server Album',
  duration: Duration(minutes: 3),
  artworkId: 'server-track-1',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
);

const Track _otherRealTrack = Track(
  id: 'server-track-2',
  title: 'Another Song',
  artistId: 'server-artist-1',
  artistName: 'Server Artist',
  albumId: 'server-album-1',
  albumName: 'Server Album',
  duration: Duration(minutes: 3),
  artworkId: 'server-track-2',
  trackNumber: 2,
  isExplicit: false,
  variantKey: 'lossless',
);

/// Un resultado del proveedor (`externalTrackListItem`): sin id de catálogo y
/// con `variantKey` vacío.
const Track _externalTrack = Track(
  id: 'dQw4w9WgXcQ',
  title: 'External Song',
  artistId: '',
  artistName: 'External Artist',
  albumId: null,
  albumName: null,
  duration: Duration(minutes: 3),
  artworkId: 'dQw4w9WgXcQ',
  trackNumber: 0,
  isExplicit: false,
  variantKey: '',
);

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

ProviderContainer _container(
  FakeLibrarySavesRepository server, {
  bool canManageLibrary = true,
}) {
  FakeSignedInSession.userId = 'user-a';
  return ProviderContainer(
    overrides: [
      ...quietDownloadsSync,
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      sessionControllerProvider.overrideWith(
        canManageLibrary
            ? FakeLibraryOwnerSession.new
            : FakeSignedInSession.new,
      ),
      librarySavesRepositoryProvider.overrideWithValue(server),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
    ],
  );
}

Future<void> _pumpHome(WidgetTester tester, ProviderContainer container) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 915);
  addTearDown(tester.view.reset);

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

Future<void> _pumpPlayer(
  WidgetTester tester,
  ProviderContainer container,
) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 915);
  addTearDown(tester.view.reset);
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
}

void main() {
  setUpAll(_loadFonts);

  late FakeLibrarySavesRepository server;
  late ProviderContainer container;

  setUp(() {
    server = FakeLibrarySavesRepository();
    container = _container(server);
    addTearDown(container.dispose);
  });

  void play(Track track) {
    container
        .read(playbackControllerProvider.notifier)
        .playTrack(track.id, track: track);
  }

  String? toastMessage() => container.read(toastControllerProvider).message;

  Finder likeHeart() => find.bySemanticsLabel(AppStrings.actionLike);

  // El corazón de la fila del mini-reproductor: el padre directo del botón de
  // play/pausa (con la pista sonando anuncia "Pause"). La Home también pinta
  // corazones, así que no basta con el icono.
  Finder miniHeart() => find.descendant(
    of: find
        .ancestor(
          of: find.bySemanticsLabel(AppStrings.playerPause).first,
          matching: find.byType(Row),
        )
        .first,
    matching: find.byIcon(Icons.favorite_border),
  );

  group('mini-reproductor', () {
    testWidgets('el corazón con una pista real llama al repositorio y avisa', (
      WidgetTester tester,
    ) async {
      await _pumpHome(tester, container);
      play(_realTrack);
      await tester.pump();
      await tester.pump();
      server.calls.clear();

      expect(miniHeart(), findsOneWidget);
      await tester.tap(likeHeart().last);
      await tester.pump();
      await tester.pump();

      expect(server.calls, contains('likeTrack:${_realTrack.id}'));
      expect(toastMessage(), AppStrings.favAdded);
      expect(find.bySemanticsLabel(AppStrings.actionUnlike), findsWidgets);
    });

    testWidgets('sin library.manage.own el mini no pinta corazón', (
      WidgetTester tester,
    ) async {
      container = _container(server, canManageLibrary: false);
      addTearDown(container.dispose);
      await _pumpHome(tester, container);
      play(_realTrack);
      await tester.pump();
      await tester.pump();

      expect(find.bySemanticsLabel(AppStrings.playerPause), findsWidgets);
      expect(miniHeart(), findsNothing);
    });

    testWidgets('al cambiar de pista pide contains una sola vez por pista', (
      WidgetTester tester,
    ) async {
      server.likedTrackIds.add(_otherRealTrack.id);
      await _pumpHome(tester, container);
      play(_realTrack);
      await tester.pump();
      await tester.pump();
      play(_otherRealTrack);
      await tester.pump();
      await tester.pump();

      expect(
        server.calls.where((String c) => c.startsWith('likedContains:')),
        <String>[
          'likedContains:${_realTrack.id}',
          'likedContains:${_otherRealTrack.id}',
        ],
      );
      expect(find.bySemanticsLabel(AppStrings.actionUnlike), findsWidgets);
    });

    testWidgets('una pista externa: el mini no pinta corazón y no pide '
        'contains', (WidgetTester tester) async {
      await _pumpHome(tester, container);
      play(_externalTrack);
      await tester.pump();
      await tester.pump();

      expect(find.bySemanticsLabel(AppStrings.playerPause), findsWidgets);
      expect(miniHeart(), findsNothing);
      expect(
        server.calls.where((String c) => c.startsWith('likedContains:')),
        isEmpty,
      );
    });
  });

  group('reproductor', () {
    testWidgets('el corazón con una pista real llama al repositorio y avisa', (
      WidgetTester tester,
    ) async {
      play(_realTrack);
      await _pumpPlayer(tester, container);
      await tester.pump();

      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pump();
      await tester.pump();

      expect(server.calls, contains('likeTrack:${_realTrack.id}'));
      expect(toastMessage(), AppStrings.favAdded);
    });

    testWidgets('sin library.manage.own el reproductor no pinta corazón', (
      WidgetTester tester,
    ) async {
      container = _container(server, canManageLibrary: false);
      addTearDown(container.dispose);
      play(_realTrack);
      await _pumpPlayer(tester, container);
      await tester.pump();

      expect(find.byIcon(Icons.favorite_border_rounded), findsNothing);
      expect(find.byIcon(Icons.favorite_rounded), findsNothing);
    });

    testWidgets('la pista que ya estaba likeada se pinta rellena', (
      WidgetTester tester,
    ) async {
      server.likedTrackIds.add(_realTrack.id);
      play(_realTrack);
      await _pumpPlayer(tester, container);
      await tester.pump();
      await tester.pump();

      expect(find.byIcon(Icons.favorite_rounded), findsOneWidget);
    });

    testWidgets('una pista externa: el reproductor no pinta corazón y no '
        'pide contains', (WidgetTester tester) async {
      play(_externalTrack);
      await _pumpPlayer(tester, container);
      await tester.pump();

      expect(find.byIcon(Icons.favorite_border_rounded), findsNothing);
      expect(
        server.calls.where((String c) => c.startsWith('likedContains:')),
        isEmpty,
      );
    });
  });
}
