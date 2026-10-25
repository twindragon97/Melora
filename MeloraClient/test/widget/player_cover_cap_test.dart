// M27 C8 (D-247.3): la portada del reproductor móvil no pasa de
// max(400, 1200 / devicePixelRatio) px lógicos, así que una tableta nunca
// pide más de 1200 px físicos. Los móviles no cambian.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/player/player_screen.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';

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

Future<double> _coverSize(
  WidgetTester tester, {
  required Size logical,
  required double dpr,
}) async {
  tester.view.devicePixelRatio = dpr;
  tester.view.physicalSize = logical * dpr;
  addTearDown(tester.view.reset);
  FakeSignedInSession.userId = 'user-a';
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadsSync,
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      sessionControllerProvider.overrideWith(FakeSignedInSession.new),
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
    ],
  );
  addTearDown(container.dispose);
  container
      .read(playbackControllerProvider.notifier)
      .playTrack(_track.id, track: _track);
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
  final Size size = tester.getSize(find.byType(ArtworkImage).first);
  expect(size.width, size.height);
  return size.width;
}

void main() {
  testWidgets('un móvil (393x852, dpr 3) no cambia: manda el ancho', (
    WidgetTester tester,
  ) async {
    final double side = await _coverSize(
      tester,
      logical: const Size(393, 852),
      dpr: 3,
    );
    expect(side, lessThan(393));
    expect(side, greaterThan(300));
  });

  testWidgets('tableta vertical (1024x1366, dpr 2): 600', (
    WidgetTester tester,
  ) async {
    expect(
      await _coverSize(tester, logical: const Size(1024, 1366), dpr: 2),
      600,
    );
  });

  testWidgets('tableta a dpr 1 con sitio de sobra: el tope es 1200', (
    WidgetTester tester,
  ) async {
    expect(
      await _coverSize(tester, logical: const Size(1600, 2400), dpr: 1),
      1200,
    );
  });

  testWidgets('tableta a dpr 1 más estrecha que el tope: manda el ancho', (
    WidgetTester tester,
  ) async {
    final double side = await _coverSize(
      tester,
      logical: const Size(1024, 1366),
      dpr: 1,
    );
    expect(side, lessThan(1024));
    expect(side, greaterThan(900));
  });

  testWidgets('apaisado (1366x1024, dpr 2): manda el alto, bajo el tope', (
    WidgetTester tester,
  ) async {
    final double side = await _coverSize(
      tester,
      logical: const Size(1366, 1024),
      dpr: 2,
    );
    expect(side, lessThanOrEqualTo(600));
    expect(side, lessThan(1024));
  });
}
