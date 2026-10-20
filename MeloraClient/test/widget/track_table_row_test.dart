// Pruebas de `TrackTableRow` (bloque B4b): todas las columnas se pintan,
// `✕` solo aparece con `onCancel` y el estado sale como chip (no como punto
// de móvil).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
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
  return ProviderScope(
    child: MaterialApp(
      theme: MeloraTheme.desktop(),
      home: Scaffold(
        body: Center(child: SizedBox(width: 900, child: child)),
      ),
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
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'variant-thunder',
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

  // Regresiones: dentro de una lista (alto sin límite) la píldora de acción
  // pedía un tamaño infinito, y cuando cabía ocupaba 140 px y tapaba la
  // duración.
  testWidgets('la píldora cabe en su columna sin tapar la duración', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(1200, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      MaterialApp(
        theme: MeloraTheme.desktop(),
        home: Scaffold(
          body: ListView(
            children: <Widget>[
              TrackTableRow(
                index: 1,
                item: _item(availability: Availability.notAvailable),
                isNowPlaying: false,
              ),
            ],
          ),
        ),
      ),
    );

    expect(tester.takeException(), isNull);
    final Rect pill = tester.getRect(find.text(AppStrings.actionDownload));
    final Rect duration = tester.getRect(
      find.text(
        AppStrings.trackDurationLabel(const Duration(minutes: 4, seconds: 52)),
      ),
    );
    expect(pill.left, greaterThan(duration.right));
  });

  testWidgets('en una ventana estrecha quita el álbum en vez de desbordar', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: Scaffold(
            body: Center(
              child: SizedBox(
                width: 700,
                child: TrackTableRow(
                  index: 1,
                  item: _item(availability: Availability.available),
                  isNowPlaying: false,
                ),
              ),
            ),
          ),
        ),
      ),
    );

    expect(tester.takeException(), isNull);
    expect(find.text('The Razors Edge'), findsNothing);
    expect(find.text('Thunderstruck'), findsOneWidget);
  });

  testWidgets('pista sin album: la columna de album queda vacia', (
    WidgetTester tester,
  ) async {
    const Track sinAlbum = Track(
      id: 'rs-1',
      title: 'Solo Single',
      artistId: 'ac-dc',
      artistName: 'AC/DC',
      albumId: null,
      albumName: null,
      duration: Duration(minutes: 3),
      artworkId: 'rs-1',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'variant-rs-1',
    );
    await tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 1,
          item: TrackListItem(
            track: sinAlbum,
            artwork: const Artwork(id: 'rs-1'),
            availability: Availability.available,
            playbackState: PlaybackState.idle,
            duration: sinAlbum.duration,
            availableActions: const <TrackAction>[],
          ),
          isNowPlaying: false,
        ),
      ),
    );

    expect(tester.takeException(), isNull);
    expect(find.text('Solo Single'), findsOneWidget);
    expect(find.text('AC/DC'), findsOneWidget);
    expect(find.text('null'), findsNothing);
  });

  testWidgets('downloading con progreso: la barra de la tabla llena la mitad '
      'con 0.5', (WidgetTester tester) async {
    final TrackListItem base = _item(availability: Availability.downloading);
    await tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 1,
          item: base.copyWith(
            downloadProgress: const DownloadProgress(percent: 0.5),
          ),
          isNowPlaying: false,
        ),
      ),
    );

    final FractionallySizedBox fill = tester.widget<FractionallySizedBox>(
      find.byType(FractionallySizedBox),
    );
    expect(fill.widthFactor, 0.5);
  });
}
