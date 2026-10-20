// Pruebas de `TrackRow` (bloque B4b): el botón de acción sale del estado
// de la pista sin mezclar `failed` y `needsPick`, la barra de descarga y el
// ecualizador aparecen cuando corresponde, y las dos vías del menú de
// acciones (`⋯` y pulsación larga) llegan al mismo `onLongPress`.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_gradients.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/domain/user_state.dart';
import 'package:melora_client/ui/download_bar.dart';
import 'package:melora_client/ui/equalizer_bars.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/track_row.dart';

Widget _wrap(Widget child) {
  return ProviderScope(child: MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  ));
}

Track _track() {
  return const Track(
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
}

TrackListItem _item({
  required Availability availability,
  DownloadProgress? progress,
  PlaybackState playbackState = PlaybackState.idle,
}) {
  final Track track = _track();
  final TrackListItem draft = TrackListItem(
    track: track,
    artwork: const Artwork(id: 'thunder-art'),
    availability: availability,
    downloadProgress: progress,
    playbackState: playbackState,
    duration: track.duration,
    availableActions: const <TrackAction>[],
  );
  return draft.copyWith(
    availableActions: trackActionsFor(draft, <Permission>{
      Permission.downloadsRequest,
    }),
  );
}

Finder _likedDot() => find.byWidgetPredicate(
  (Widget widget) =>
      widget is Container &&
      widget.decoration is BoxDecoration &&
      (widget.decoration! as BoxDecoration).gradient == AppGradients.likedDot,
);

void main() {
  // M8 C9a: el like sale de `user_state` de la fila, no del objeto Track.
  testWidgets('una fila con user_state.isLiked se pinta con like', (
    WidgetTester tester,
  ) async {
    final TrackListItem liked = _item(
      availability: Availability.available,
    ).copyWith(userState: const TrackUserState(isLiked: true));
    await tester.pumpWidget(_wrap(TrackRow(item: liked, isNowPlaying: false)));

    expect(_likedDot(), findsOneWidget);
  });

  testWidgets('una fila sin like no pinta el punto', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.available),
          isNowPlaying: false,
        ),
      ),
    );

    expect(_likedDot(), findsNothing);
  });

  testWidgets('failed ofrece Try again y nunca Choose version', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.failed),
          isNowPlaying: false,
        ),
      ),
    );

    expect(find.text(AppStrings.actionRetryDownload), findsOneWidget);
    expect(find.text(AppStrings.actionChoosePick), findsNothing);
  });

  testWidgets('needsPick ofrece Choose version y nunca Try again', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.needsPick),
          isNowPlaying: false,
        ),
      ),
    );

    // En la fila, la píldora dice "Choose" (como el prototipo); el texto
    // largo "Choose version" queda para el menú. Lo que no cambia es la regla:
    // una pista que espera selección nunca ofrece reintentar.
    expect(find.text(AppStrings.rowActionChoose), findsOneWidget);
    expect(find.text(AppStrings.actionRetryDownload), findsNothing);
  });

  testWidgets('available no lleva píldora ni etiqueta: enseña la duración', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.available),
          isNowPlaying: false,
        ),
      ),
    );

    // En el prototipo, estar en el servidor es lo normal: la fila no lo
    // señala, y se reproduce tocando la fila entera.
    expect(find.text('4:52'), findsOneWidget);
    expect(find.text(AppStrings.actionDownload), findsNothing);
    expect(find.text(AppStrings.actionRetryDownload), findsNothing);
    expect(find.text(AppStrings.rowActionChoose), findsNothing);
    expect(find.text('On your server'), findsNothing);
  });

  testWidgets('notAvailable enseña su estado y la píldora Download', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.notAvailable),
          isNowPlaying: false,
        ),
      ),
    );

    expect(find.text('Not on your server'), findsOneWidget);
    expect(find.text(AppStrings.actionDownload), findsOneWidget);
  });

  testWidgets('downloading muestra la barra de progreso', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(
            availability: Availability.downloading,
            progress: const DownloadProgress(percent: 0.4),
          ),
          isNowPlaying: false,
        ),
      ),
    );

    expect(find.byType(DownloadBar), findsOneWidget);
    expect(find.text('40%'), findsOneWidget);
  });

  testWidgets('el relleno de la barra es la fracción recibida (0.5 = mitad)', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(
            availability: Availability.downloading,
            progress: const DownloadProgress(percent: 0.5),
          ),
          isNowPlaying: false,
        ),
      ),
    );

    final FractionallySizedBox fill = tester.widget<FractionallySizedBox>(
      find.descendant(
        of: find.byType(DownloadBar),
        matching: find.byType(FractionallySizedBox),
      ),
    );
    expect(fill.widthFactor, 0.5);
    expect(find.text('50%'), findsOneWidget);
  });

  testWidgets('la pista en reproducción muestra el ecualizador', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.available),
          isNowPlaying: true,
          isPlaying: true,
        ),
      ),
    );
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.byType(EqualizerBars), findsOneWidget);
  });

  // Regresión D-122: el ecualizador tiene que moverse por lo que dice el
  // reproductor local (`isPlaying`), nunca por `item.playbackState` -- ese
  // campo es la foto que trae el servidor y para un catálogo real se queda
  // en `idle` para siempre, aunque la pista esté sonando aquí mismo.
  testWidgets(
    'con playbackState=idle del servidor, isPlaying=true sigue animando',
    (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          TrackRow(
            item: _item(
              availability: Availability.available,
              playbackState: PlaybackState.idle,
            ),
            isNowPlaying: true,
            isPlaying: true,
          ),
        ),
      );
      await tester.pump(const Duration(milliseconds: 100));

      final EqualizerBars bars = tester.widget<EqualizerBars>(
        find.byType(EqualizerBars),
      );
      expect(bars.isAnimating, isTrue);
    },
  );

  testWidgets('onAction devuelve la TrackAction correcta', (
    WidgetTester tester,
  ) async {
    TrackAction? tapped;
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.notAvailable),
          isNowPlaying: false,
          onAction: (TrackAction action) => tapped = action,
        ),
      ),
    );

    await tester.tap(find.text(AppStrings.actionDownload));
    await tester.pump();

    expect(tapped, TrackAction.download);
  });

  testWidgets('la pulsación larga dispara el menú de acciones', (
    WidgetTester tester,
  ) async {
    bool longPressed = false;
    await tester.pumpWidget(
      _wrap(
        TrackRow(
          item: _item(availability: Availability.available),
          isNowPlaying: false,
          onLongPress: () => longPressed = true,
        ),
      ),
    );

    await tester.longPress(find.byType(TrackRow));
    await tester.pump();

    expect(longPressed, isTrue);
  });

  // Regresión: con la canción en pausa el ecualizador de la fila seguía
  // moviéndose como si sonara.
  group('ecualizador de la pista actual', () {
    for (final (bool isPlaying, bool animating) in <(bool, bool)>[
      (true, true),
      (false, false),
    ]) {
      testWidgets(
        'isPlaying=$isPlaying: ${animating ? 'se mueve' : 'quieto'}',
        (WidgetTester tester) async {
          await tester.pumpWidget(
            _wrap(
              TrackRow(
                item: _item(availability: Availability.available),
                isNowPlaying: true,
                isPlaying: isPlaying,
              ),
            ),
          );
          final EqualizerBars bars = tester.widget<EqualizerBars>(
            find.byType(EqualizerBars),
          );
          expect(bars.isAnimating, animating);
        },
      );
    }
  });

  group('pista sin album (ADR-0020 §1.1)', () {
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

    testWidgets('el subtitulo es solo el artista, sin separador ni "null"', (
      WidgetTester tester,
    ) async {
      final TrackListItem item = TrackListItem(
        track: sinAlbum,
        artwork: const Artwork(id: 'rs-1'),
        availability: Availability.available,
        playbackState: PlaybackState.idle,
        duration: sinAlbum.duration,
        availableActions: const <TrackAction>[],
      );
      await tester.pumpWidget(
        _wrap(
          TrackRow(
            item: item,
            isNowPlaying: false,
            subtitle: sinAlbum.artistAndAlbumLabel,
          ),
        ),
      );

      expect(tester.takeException(), isNull);
      expect(find.text('AC/DC'), findsOneWidget);
      expect(find.textContaining('null'), findsNothing);
      expect(find.textContaining('·'), findsNothing);
    });
  });
}
