// Revision de pantallas M10 (hallazgos 4 y 6): las filas del catalogo simulado
// no ofrecen like (su id no existe en el servidor: un `PUT` acabaria en 404 y
// en dos avisos), la cola lee el estado real de las pistas reales, y el aviso
// de like de `handleTrackAction` usa el texto de la shell en la que se pulsa.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_gradients.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user_state.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/player/queue_screen.dart';
import 'package:melora_client/state/catalog_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';

const Track _serverTrack = Track(
  id: 'server-track-not-in-mock-catalog',
  title: 'Server Only Song',
  artistId: 'server-artist-1',
  artistName: 'Server Artist',
  albumId: 'server-album-1',
  albumName: 'Server Album',
  duration: Duration(minutes: 3),
  artworkId: 'server-track-not-in-mock-catalog',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
);

ProviderContainer _container(
  FakeLibrarySavesRepository server, {
  required SessionController Function() session,
  MeloraShell shell = MeloraShell.mobile,
}) {
  FakeSignedInSession.userId = 'user-a';
  return ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(session),
      librarySavesRepositoryProvider.overrideWithValue(server),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
    ],
  );
}

Finder _likedDot() => find.byWidgetPredicate(
  (Widget widget) =>
      widget is Container &&
      widget.decoration is BoxDecoration &&
      (widget.decoration! as BoxDecoration).gradient == AppGradients.likedDot,
);

void main() {
  group('filas del catalogo simulado', () {
    test('no ofrecen like ni unlike', () {
      final ProviderContainer container = _container(
        FakeLibrarySavesRepository(),
        session: FakeLibraryOwnerSession.new,
      );
      addTearDown(container.dispose);
      final CatalogController catalog = container.read(
        catalogControllerProvider.notifier,
      );

      final List<TrackListItem> items = catalog.buildTrackListItems(
        trackIds: <String>['track-thunder', 'track-back-in-black'],
        viewerUserId: 'user-a',
        viewerPermissions: const {},
      );

      expect(items, isNotEmpty);
      for (final TrackListItem item in items) {
        expect(item.availableActions, isNot(contains(TrackAction.like)));
        expect(item.availableActions, isNot(contains(TrackAction.unlike)));
        expect(item.availableActions, contains(TrackAction.addToPlaylist));
      }
    });
  });

  group('cola', () {
    Future<void> pumpQueue(
      WidgetTester tester,
      ProviderContainer container,
      List<String> ids,
    ) async {
      container
          .read(queueControllerProvider.notifier)
          .setQueue(
            <String>['track-back-in-black', ...ids],
            fromLabel: 'Server',
            tracksByTrackId: <String, Track>{_serverTrack.id: _serverTrack},
          );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-back-in-black');
      tester.view.physicalSize = const Size(412, 915);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const QueueScreen(),
          ),
        ),
      );
      for (int i = 0; i < 4; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
    }

    testWidgets(
      'una pista real likeada muestra el punto y su menu dice Unlike',
      (WidgetTester tester) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          likedTrackIds: <String>{_serverTrack.id},
        );
        final ProviderContainer container = _container(
          server,
          session: FakeLibraryOwnerSession.new,
        );
        addTearDown(container.dispose);

        await pumpQueue(tester, container, <String>[_serverTrack.id]);

        expect(server.calls, contains('likedContains:${_serverTrack.id}'));
        expect(_likedDot(), findsOneWidget);

        await tester.longPress(find.text(_serverTrack.title));
        for (int i = 0; i < 6; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }
        expect(find.text(AppStrings.actionUnlike), findsOneWidget);
        expect(find.text(AppStrings.actionLike), findsNothing);
      },
    );

    testWidgets('sin library.manage.own la cola no ofrece like', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _container(
        FakeLibrarySavesRepository(),
        session: FakeSignedInSession.new,
      );
      addTearDown(container.dispose);

      await pumpQueue(tester, container, <String>[_serverTrack.id]);
      await tester.longPress(find.text(_serverTrack.title));
      for (int i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(find.text(AppStrings.actionLike), findsNothing);
      expect(find.text(AppStrings.actionUnlike), findsNothing);
    });

    testWidgets('una pista del catalogo simulado no ofrece like en la cola', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository();
      final ProviderContainer container = _container(
        server,
        session: FakeLibraryOwnerSession.new,
      );
      addTearDown(container.dispose);

      await pumpQueue(tester, container, <String>['track-thunder']);
      await tester.longPress(find.text('Thunderstruck'));
      for (int i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(find.text(AppStrings.actionLike), findsNothing);
      expect(
        server.calls,
        isNot(contains('likedContains:track-thunder')),
        reason: 'un id del mock de la cola no se pregunta al servidor',
      );
    });
  });

  group('aviso de like de handleTrackAction por shell', () {
    final TrackListItem item = TrackListItem(
      track: _serverTrack,
      artwork: const Artwork(id: 'server-track-not-in-mock-catalog'),
      availability: Availability.available,
      playbackState: PlaybackState.idle,
      duration: _serverTrack.duration,
      availableActions: const <TrackAction>[TrackAction.like],
      userState: const TrackUserState(),
    );

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('${shell.name}: usa el texto de su shell', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = _container(
          FakeLibrarySavesRepository(),
          session: FakeLibraryOwnerSession.new,
          shell: shell,
        );
        addTearDown(container.dispose);
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: container,
            child: MaterialApp(
              home: Consumer(
                builder: (BuildContext context, WidgetRef ref, _) => TextButton(
                  onPressed: () =>
                      handleTrackAction(context, ref, item, TrackAction.like),
                  child: const Text('like'),
                ),
              ),
            ),
          ),
        );

        await tester.tap(find.text('like'));
        await tester.pump();

        expect(
          container.read(toastControllerProvider).message,
          shell == MeloraShell.desktop
              ? AppStrings.favAddedDesktop
              : AppStrings.favAdded,
        );
      });
    }
  });
}
