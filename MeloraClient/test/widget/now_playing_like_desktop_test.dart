// M10 C3 (T1): el corazón de la barra de reproducción y del panel «Now
// playing» de escritorio escribe en el servidor por `LibrarySavesController`.
// Los dos comparten `DesktopLikeButton`; el `contains` al cambiar de pista se
// pide una sola vez aunque haya dos corazones a la vista.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/shell/desktop_now_playing_panel.dart';
import 'package:melora_client/features/shell/desktop_playback_bar.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';

/// Mínimo real de la ventana (ver `desktop_playback_bar_test.dart`).
const double _desktopTestWidth = 1000;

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

/// Un resultado del proveedor (`externalTrackListItem`): `variantKey` vacío.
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

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;

  ProviderContainer containerWith(SessionController Function() session) =>
      ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(session),
          librarySavesRepositoryProvider.overrideWithValue(server),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
        ],
      );

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository();
    container = containerWith(FakeLibraryOwnerSession.new);
    addTearDown(container.dispose);
  });

  Future<void> pumpBarAndPanel(WidgetTester tester) async {
    tester.view.physicalSize = const Size(_desktopTestWidth, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: Scaffold(
            body: Column(
              children: <Widget>[
                const SizedBox(
                  height: 400,
                  width: 320,
                  child: DesktopNowPlayingPanel(),
                ),
                SizedBox(
                  width: _desktopTestWidth,
                  child: DesktopPlaybackBar(
                    queuePanelOpen: false,
                    onToggleQueuePanel: () {},
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pump();
  }

  void play(Track track) {
    container
        .read(playbackControllerProvider.notifier)
        .playTrack(track.id, track: track);
  }

  Iterable<String> callsStartingWith(String prefix) =>
      server.calls.where((String call) => call.startsWith(prefix));

  String? toastMessage() => container.read(toastControllerProvider).message;

  Finder hearts(IconData icon) => find.byIcon(icon);

  testWidgets('el corazón de la barra llama al repositorio y avisa en '
      'minúsculas', (WidgetTester tester) async {
    play(_realTrack);
    await pumpBarAndPanel(tester);
    await tester.pump();

    await tester.tap(hearts(Icons.favorite_border_rounded).last);
    await tester.pump();
    await tester.pump();

    expect(server.calls, contains('likeTrack:${_realTrack.id}'));
    expect(toastMessage(), AppStrings.favAddedDesktop);
  });

  testWidgets('sin library.manage.own ni la barra ni el panel pintan '
      'corazón', (WidgetTester tester) async {
    container = containerWith(FakeSignedInSession.new);
    addTearDown(container.dispose);
    play(_realTrack);
    await pumpBarAndPanel(tester);
    await tester.pump();

    expect(hearts(Icons.favorite_border_rounded), findsNothing);
    expect(hearts(Icons.favorite_rounded), findsNothing);
  });

  testWidgets('el corazón del panel llama al repositorio', (
    WidgetTester tester,
  ) async {
    play(_realTrack);
    await pumpBarAndPanel(tester);
    await tester.pump();

    await tester.tap(hearts(Icons.favorite_border_rounded).first);
    await tester.pump();
    await tester.pump();

    expect(callsStartingWith('likeTrack:'), <String>[
      'likeTrack:${_realTrack.id}',
    ]);
  });

  testWidgets('quitar el like de una pista likeada llama a unlike', (
    WidgetTester tester,
  ) async {
    server.likedTrackIds.add(_realTrack.id);
    play(_realTrack);
    await pumpBarAndPanel(tester);
    await tester.pump();
    await tester.pump();

    expect(hearts(Icons.favorite_rounded), findsNWidgets(2));
    await tester.tap(hearts(Icons.favorite_rounded).last);
    await tester.pump();
    await tester.pump();

    expect(server.calls, contains('unlikeTrack:${_realTrack.id}'));
    expect(toastMessage(), AppStrings.favRemovedDesktop);
  });

  testWidgets('al cambiar de pista pide contains una sola vez aunque haya dos '
      'corazones', (WidgetTester tester) async {
    server.likedTrackIds.add(_otherRealTrack.id);
    play(_realTrack);
    await pumpBarAndPanel(tester);
    await tester.pump();
    play(_otherRealTrack);
    await tester.pump();
    await tester.pump();

    expect(callsStartingWith('likedContains:'), <String>[
      'likedContains:${_realTrack.id}',
      'likedContains:${_otherRealTrack.id}',
    ]);
    expect(hearts(Icons.favorite_rounded), findsNWidgets(2));
  });

  testWidgets('una pista externa: ni la barra ni el panel pintan corazón', (
    WidgetTester tester,
  ) async {
    play(_externalTrack);
    await pumpBarAndPanel(tester);
    await tester.pump();

    expect(callsStartingWith('likedContains:'), isEmpty);
    expect(hearts(Icons.favorite_border_rounded), findsNothing);
    expect(hearts(Icons.favorite_rounded), findsNothing);
  });

  group('hueco entre el título y el corazón del panel', () {
    // Ancho de la columna del título: el panel mide 320 y su relleno
    // horizontal suma 28.
    Future<double> titleColumnWidth(WidgetTester tester, Track track) async {
      tester.view.physicalSize = const Size(_desktopTestWidth, 800);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: const Scaffold(
              body: SizedBox(width: 320, child: DesktopNowPlayingPanel()),
            ),
          ),
        ),
      );
      await tester.pump();
      return tester
          .getSize(
            find
                .ancestor(
                  of: find.text(track.title),
                  matching: find.byType(Expanded),
                )
                .first,
          )
          .width;
    }

    testWidgets('con corazón: 12 de hueco y 36 de botón', (
      WidgetTester tester,
    ) async {
      play(_realTrack);
      expect(await titleColumnWidth(tester, _realTrack), 320 - 28 - 12 - 36);
    });

    testWidgets('sin permiso no queda hueco muerto', (
      WidgetTester tester,
    ) async {
      container = containerWith(FakeSignedInSession.new);
      addTearDown(container.dispose);
      play(_realTrack);
      expect(await titleColumnWidth(tester, _realTrack), 320 - 28);
    });

    testWidgets('con una pista externa no queda hueco muerto', (
      WidgetTester tester,
    ) async {
      play(_externalTrack);
      expect(await titleColumnWidth(tester, _externalTrack), 320 - 28);
    });
  });

  test('con el controlador ya vivo, una pista externa no pide contains pero '
      'una real sí', () async {
    container.listen(librarySavesControllerProvider, (_, _) {});
    await pumpEventQueue();
    server.calls.clear();

    play(_externalTrack);
    await pumpEventQueue();
    expect(callsStartingWith('likedContains:'), isEmpty);

    play(_realTrack);
    await pumpEventQueue();
    expect(callsStartingWith('likedContains:'), <String>[
      'likedContains:${_realTrack.id}',
    ]);
  });
}
