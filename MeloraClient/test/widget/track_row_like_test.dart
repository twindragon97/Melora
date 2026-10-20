// M10 C4: el like de las filas de pista. La acción (menú `⋯` móvil, menú de
// escritorio y corazón de la fila de escritorio) sólo se ofrece si la fila
// trae `like` en `available_actions`; el texto Like/Unlike, el corazón y el
// punto rosa del móvil salen de `likedOverrides[id] ?? row.userState.isLiked`,
// y escribir pasa por `LibrarySavesController` (nunca por el set local de
// `LibraryController`).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_gradients.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user_state.dart';
import 'package:melora_client/features/detail/desktop_track_menu.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/track_row.dart';
import 'package:melora_client/ui/track_table_row.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';

const Track _track = Track(
  id: 'thunder',
  title: 'Thunderstruck',
  artistId: 'ac-dc',
  artistName: 'AC/DC',
  albumId: 'razors-edge',
  albumName: 'The Razors Edge',
  duration: Duration(minutes: 4, seconds: 52),
  artworkId: 'thunder-art',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'variant-thunder',
);

/// Lo que el servidor manda hoy para una pista disponible: `like` (nunca
/// `unlike`, que no tiene valor de cable) entre las demás.
const List<TrackAction> _withLike = <TrackAction>[
  TrackAction.play,
  TrackAction.addToPlaylist,
  TrackAction.like,
];
const List<TrackAction> _withoutLike = <TrackAction>[
  TrackAction.play,
  TrackAction.addToPlaylist,
];

TrackListItem _item({
  List<TrackAction> actions = _withLike,
  bool isLiked = false,
}) {
  return TrackListItem(
    track: _track,
    artwork: const Artwork(id: 'thunder-art'),
    availability: Availability.available,
    playbackState: PlaybackState.idle,
    duration: _track.duration,
    availableActions: actions,
    userState: TrackUserState(isLiked: isLiked),
  );
}

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      ],
    );
    addTearDown(container.dispose);
  });

  Future<void> pump(WidgetTester tester, Widget child, {bool desktop = false}) {
    tester.view.physicalSize = const Size(1000, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    return tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: desktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
          home: Scaffold(body: Center(child: child)),
        ),
      ),
    );
  }

  Finder likedDot() => find.byWidgetPredicate(
    (Widget widget) =>
        widget is Container &&
        widget.decoration is BoxDecoration &&
        (widget.decoration! as BoxDecoration).gradient == AppGradients.likedDot,
  );

  Iterable<String> likeWrites() => server.calls.where(
    (String call) =>
        call.startsWith('likeTrack:') || call.startsWith('unlikeTrack:'),
  );

  /// Un botón que abre el menú de la fila con la misma llamada que usan las
  /// pantallas.
  Widget menuOpener(
    TrackListItem item, {
    required void Function(BuildContext, WidgetRef, TrackListItem) open,
  }) {
    return Consumer(
      builder: (BuildContext context, WidgetRef ref, _) => TextButton(
        onPressed: () => open(context, ref, item),
        child: const Text('open-menu'),
      ),
    );
  }

  Future<void> openMobileMenu(WidgetTester tester, TrackListItem item) async {
    await pump(
      tester,
      menuOpener(
        item,
        open: (BuildContext context, WidgetRef ref, TrackListItem row) =>
            showTrackActionSheet(context, ref, row),
      ),
    );
    await tester.tap(find.text('open-menu'));
    await tester.pumpAndSettle();
  }

  Future<void> openDesktopMenu(WidgetTester tester, TrackListItem item) async {
    await pump(
      tester,
      menuOpener(
        item,
        open: (BuildContext context, WidgetRef ref, TrackListItem row) =>
            showDesktopTrackMenu(context, ref, row, const Offset(300, 300)),
      ),
      desktop: true,
    );
    await tester.tap(find.text('open-menu'));
    await tester.pumpAndSettle();
  }

  group('menú ⋯ móvil', () {
    testWidgets('con like en available_actions dice Like y escribe en el '
        'servidor', (WidgetTester tester) async {
      await openMobileMenu(tester, _item());

      expect(find.text(AppStrings.actionLike), findsOneWidget);
      expect(find.text(AppStrings.actionUnlike), findsNothing);

      await tester.tap(find.text(AppStrings.actionLike));
      await tester.pumpAndSettle();

      expect(likeWrites(), <String>['likeTrack:thunder']);
      expect(
        container.read(librarySavesControllerProvider).likedOverrides,
        <String, bool>{'thunder': true},
      );
    });

    testWidgets('una fila que el servidor dice likeada ofrece Unlike', (
      WidgetTester tester,
    ) async {
      await openMobileMenu(tester, _item(isLiked: true));

      expect(find.text(AppStrings.actionUnlike), findsOneWidget);
      expect(find.text(AppStrings.actionLike), findsNothing);

      await tester.tap(find.text(AppStrings.actionUnlike));
      await tester.pumpAndSettle();

      expect(likeWrites(), <String>['unlikeTrack:thunder']);
    });

    testWidgets('el override manda sobre user_state', (
      WidgetTester tester,
    ) async {
      // La fila trae `isLiked: false`, pero el usuario ya le dio like.
      await container
          .read(librarySavesControllerProvider.notifier)
          .like('thunder');
      server.calls.clear();

      await openMobileMenu(tester, _item());

      expect(find.text(AppStrings.actionUnlike), findsOneWidget);
      expect(find.text(AppStrings.actionLike), findsNothing);
    });

    testWidgets('sin like en available_actions no ofrece Like ni Unlike', (
      WidgetTester tester,
    ) async {
      await openMobileMenu(tester, _item(actions: _withoutLike));

      expect(find.text(AppStrings.actionAddToPlaylist), findsOneWidget);
      expect(find.text(AppStrings.actionLike), findsNothing);
      expect(find.text(AppStrings.actionUnlike), findsNothing);
    });
  });

  group('menú de escritorio', () {
    testWidgets('con like dice Like y escribe en el servidor', (
      WidgetTester tester,
    ) async {
      await openDesktopMenu(tester, _item());

      expect(find.text(AppStrings.actionLike), findsOneWidget);
      await tester.tap(find.text(AppStrings.actionLike));
      await tester.pumpAndSettle();

      expect(likeWrites(), <String>['likeTrack:thunder']);
    });

    testWidgets('una fila likeada ofrece Unlike', (WidgetTester tester) async {
      await openDesktopMenu(tester, _item(isLiked: true));

      expect(find.text(AppStrings.actionUnlike), findsOneWidget);
      await tester.tap(find.text(AppStrings.actionUnlike));
      await tester.pumpAndSettle();

      expect(likeWrites(), <String>['unlikeTrack:thunder']);
    });

    testWidgets('sin like no ofrece Like ni Unlike', (
      WidgetTester tester,
    ) async {
      await openDesktopMenu(tester, _item(actions: _withoutLike));

      expect(find.text(AppStrings.actionAddToPlaylist), findsOneWidget);
      expect(find.text(AppStrings.actionLike), findsNothing);
      expect(find.text(AppStrings.actionUnlike), findsNothing);
    });
  });

  group('corazón de la fila de escritorio', () {
    Widget tableRow(TrackListItem item, ValueChanged<TrackAction> onAction) {
      return SizedBox(
        width: 900,
        child: TrackTableRow(
          index: 1,
          item: item,
          isNowPlaying: false,
          onAction: onAction,
        ),
      );
    }

    testWidgets('una fila sin like no pinta corazón', (
      WidgetTester tester,
    ) async {
      await pump(
        tester,
        tableRow(_item(actions: _withoutLike), (_) {}),
        desktop: true,
      );

      expect(find.byIcon(Icons.favorite_border_rounded), findsNothing);
      expect(find.byIcon(Icons.favorite_rounded), findsNothing);
    });

    testWidgets('una fila con like pinta el corazón y pide la acción', (
      WidgetTester tester,
    ) async {
      final List<TrackAction> actions = <TrackAction>[];
      await pump(tester, tableRow(_item(), actions.add), desktop: true);

      await tester.tap(find.byIcon(Icons.favorite_border_rounded));
      await tester.pump();

      expect(actions, <TrackAction>[TrackAction.like]);
    });

    testWidgets('el override pinta el corazón relleno aunque la fila diga '
        'que no', (WidgetTester tester) async {
      await container
          .read(librarySavesControllerProvider.notifier)
          .like('thunder');
      await pump(tester, tableRow(_item(), (_) {}), desktop: true);

      expect(find.byIcon(Icons.favorite_rounded), findsOneWidget);
    });

    testWidgets('el override de «ya no» apaga el corazón de una fila likeada', (
      WidgetTester tester,
    ) async {
      await container
          .read(librarySavesControllerProvider.notifier)
          .unlike('thunder');
      await pump(tester, tableRow(_item(isLiked: true), (_) {}), desktop: true);

      expect(find.byIcon(Icons.favorite_border_rounded), findsOneWidget);
      expect(find.byIcon(Icons.favorite_rounded), findsNothing);
    });
  });

  group('punto de «en Liked» del móvil', () {
    testWidgets('sale por el override aunque la fila no diga like', (
      WidgetTester tester,
    ) async {
      await container
          .read(librarySavesControllerProvider.notifier)
          .like('thunder');
      await pump(tester, TrackRow(item: _item(), isNowPlaying: false));

      expect(likedDot(), findsOneWidget);
    });

    testWidgets('se apaga con el override «ya no» aunque la fila diga like', (
      WidgetTester tester,
    ) async {
      await container
          .read(librarySavesControllerProvider.notifier)
          .unlike('thunder');
      await pump(
        tester,
        TrackRow(item: _item(isLiked: true), isNowPlaying: false),
      );

      expect(likedDot(), findsNothing);
    });

    testWidgets('sin override manda user_state', (WidgetTester tester) async {
      await pump(
        tester,
        TrackRow(item: _item(isLiked: true), isNowPlaying: false),
      );

      expect(likedDot(), findsOneWidget);
    });
  });
}
