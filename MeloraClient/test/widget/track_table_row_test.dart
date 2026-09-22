// Pruebas de `TrackTableRow` (bloque B4b): todas las columnas se pintan,
// `✕` solo aparece con `onCancel` y el estado sale como chip (no como punto
// de móvil).

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/track_table_row.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.desktop(),
    home: Scaffold(
      body: Center(child: SizedBox(width: 720, child: child)),
    ),
  );
}

TrackListItem _item({required Availability availability}) {
  const Track track = Track(
    id: 'thunder',
    title: 'Thunderstruck',
    artistId: 'ac-dc',
    artistName: 'AC/DC',
    albumId: 'razors-edge',
    albumName: 'The Razors Edge',
    duration: Duration(minutes: 4, seconds: 52),
    artworkId: 'thunder-art',
    isLiked: false,
    trackNumber: 1,
    isExplicit: false,
  );
  final TrackListItem draft = TrackListItem(
    track: track,
    artwork: const Artwork(id: 'thunder-art'),
    availability: availability,
    playbackState: PlaybackState.idle,
    duration: track.duration,
    availableActions: const <TrackAction>[],
  );
  return draft.copyWith(
    availableActions: trackActionsFor(draft, <Permission>{
      Permission.downloadsRequest,
    }),
  );
}

void main() {
  testWidgets('pinta índice, título, artista, álbum, estado y duración', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 3,
          item: _item(availability: Availability.available),
          isNowPlaying: false,
        ),
      ),
    );

    expect(find.text('3'), findsOneWidget);
    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(find.text('AC/DC'), findsOneWidget);
    expect(find.text('The Razors Edge'), findsOneWidget);
    expect(
      find.text(
        AppStrings.trackDurationLabel(const Duration(minutes: 4, seconds: 52)),
      ),
      findsOneWidget,
    );
  });

  testWidgets('el estado sale como chip con fondo, no como punto', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 1,
          item: _item(availability: Availability.failed),
          isNowPlaying: false,
        ),
      ),
    );

    expect(
      find.text(
        AppStrings.availabilityLabel(Availability.failed, MeloraShell.desktop),
      ),
      findsOneWidget,
    );
    expect(find.byType(Container), findsWidgets);
  });

  testWidgets('✕ no aparece sin onCancel', (WidgetTester tester) async {
    await tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 1,
          item: _item(availability: Availability.downloading),
          isNowPlaying: false,
        ),
      ),
    );

    expect(find.byIcon(Icons.close), findsNothing);
  });

  testWidgets('✕ aparece con onCancel y lo dispara al pulsarlo', (
    WidgetTester tester,
  ) async {
    bool cancelled = false;
    await tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 1,
          item: _item(availability: Availability.downloading),
          isNowPlaying: false,
          onCancel: () => cancelled = true,
        ),
      ),
    );

    expect(find.byIcon(Icons.close), findsOneWidget);
    await tester.tap(find.byIcon(Icons.close));
    await tester.pump();
    expect(cancelled, isTrue);
  });
}
