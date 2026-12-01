// M30 B5: el corazón de «me gusta» de la barra de escritorio es un ICONO sobre
// superficie, no marca: usa `pinkLight`, que sí se oscurece en claro, igual que
// los del móvil y el de `TrackTableRow` (B3).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/shell/desktop_playback_bar.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';

const Track _track = Track(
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

Future<Color> _likedHeartColor(WidgetTester tester) async {
  final FakeLibrarySavesRepository server = FakeLibrarySavesRepository()
    ..likedTrackIds.add(_track.id);
  FakeSignedInSession.userId = 'user-a';
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(FakeLibraryOwnerSession.new),
      librarySavesRepositoryProvider.overrideWithValue(server),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: const MaterialApp(
        home: Scaffold(
          body: Center(child: DesktopLikeButton(track: _track, size: 32)),
        ),
      ),
    ),
  );
  await container.read(librarySavesControllerProvider.notifier).like(_track.id);
  await tester.pump();
  return tester.widget<Icon>(find.byIcon(Icons.favorite_rounded)).color!;
}

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  testWidgets('el corazón marcado de escritorio usa el acento legible', (
    WidgetTester tester,
  ) async {
    AppColors.activate(AppPalette.light);
    final Color heart = await _likedHeartColor(tester);

    expect(heart, AppPalette.light.pinkLight);
    expect(heart, isNot(AppPalette.light.pink));
  });
}
