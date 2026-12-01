// M30 B3: el corazón de "Me gusta" es un ICONO sobre superficie, no marca. Con
// `pink` (#E91E8C, ~3,8:1 sobre blanco) no pasa AA en claro, así que usa
// `pinkLight`, que sí se oscurece. El degradado de marca no se toca.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user_state.dart';
import 'package:melora_client/ui/track_table_row.dart';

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

Future<Color> _heartColor(WidgetTester tester) async {
  await tester.pumpWidget(
    ProviderScope(
      child: MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 1200,
            child: TrackTableRow(
              index: 0,
              isNowPlaying: false,
              item: TrackListItem(
                track: _track,
                artwork: const Artwork(id: 'thunder-art'),
                availability: Availability.available,
                playbackState: PlaybackState.idle,
                duration: _track.duration,
                availableActions: const <TrackAction>[
                  TrackAction.play,
                  TrackAction.like,
                ],
                userState: const TrackUserState(isLiked: true),
              ),
            ),
          ),
        ),
      ),
    ),
  );
  return tester.widget<Icon>(find.byIcon(Icons.favorite_rounded)).color!;
}

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  testWidgets('el corazón marcado usa el acento legible, no el de marca', (
    tester,
  ) async {
    AppColors.activate(AppPalette.light);
    final Color heart = await _heartColor(tester);

    expect(heart, AppPalette.light.pinkLight);
    expect(heart, isNot(AppPalette.light.pink));
  });
}
