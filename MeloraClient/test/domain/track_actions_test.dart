// Pruebas de `trackActionsFor` (m0-client-architecture.md §5, bloque B1):
// una prueba por regla de derivación.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/domain/user_state.dart';

TrackListItem _item({
  required Availability availability,
  bool isLiked = false,
}) {
  const Track track = Track(
    id: 'track-1',
    title: 'Thunderstruck',
    artistId: 'artist-1',
    artistName: 'AC/DC',
    albumId: 'album-1',
    albumName: 'The Razors Edge',
    duration: Duration(minutes: 4, seconds: 52),
    artworkId: 'artwork-1',
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'variant-1',
  );
  return TrackListItem(
    track: track,
    artwork: const Artwork(id: 'artwork-1'),
    availability: availability,
    playbackState: PlaybackState.idle,
    duration: track.duration,
    availableActions: const <TrackAction>[],
    userState: TrackUserState(isLiked: isLiked),
  );
}

void main() {
  group('trackActionsFor', () {
    test('available ofrece play, playNext y addToQueue', () {
      final TrackListItem item = _item(availability: Availability.available);
      final List<TrackAction> actions = trackActionsFor(item, const {});

      expect(actions, contains(TrackAction.play));
      expect(actions, contains(TrackAction.playNext));
      expect(actions, contains(TrackAction.addToQueue));
    });

    test('failed ofrece retryDownload y nunca choosePick', () {
      final TrackListItem item = _item(availability: Availability.failed);
      final List<TrackAction> actions = trackActionsFor(item, const {});

      expect(actions, contains(TrackAction.retryDownload));
      expect(actions, isNot(contains(TrackAction.choosePick)));
    });

    test('needsPick ofrece choosePick y nunca retryDownload', () {
      final TrackListItem item = _item(availability: Availability.needsPick);
      final List<TrackAction> actions = trackActionsFor(item, const {});

      expect(actions, contains(TrackAction.choosePick));
      expect(actions, isNot(contains(TrackAction.retryDownload)));
    });

    test('downloading ofrece cancelDownload', () {
      final TrackListItem item = _item(availability: Availability.downloading);
      final List<TrackAction> actions = trackActionsFor(item, const {});

      expect(actions, contains(TrackAction.cancelDownload));
      expect(actions, isNot(contains(TrackAction.reprioritise)));
    });

    test('queued ofrece cancelDownload y reprioritise', () {
      final TrackListItem item = _item(availability: Availability.queued);
      final List<TrackAction> actions = trackActionsFor(item, const {});

      expect(actions, contains(TrackAction.cancelDownload));
      expect(actions, contains(TrackAction.reprioritise));
    });

    test(
      'notAvailable ofrece download solo con el permiso downloadsRequest',
      () {
        final TrackListItem item = _item(
          availability: Availability.notAvailable,
        );

        final List<TrackAction> withoutPermission = trackActionsFor(
          item,
          const {},
        );
        expect(withoutPermission, isNot(contains(TrackAction.download)));

        final List<TrackAction> withPermission = trackActionsFor(item, const {
          Permission.downloadsRequest,
        });
        expect(withPermission, contains(TrackAction.download));
      },
    );

    test('matching solo ofrece cancelar la solicitud propia', () {
      final TrackListItem item = _item(availability: Availability.matching);
      final List<TrackAction> actions = trackActionsFor(item, const {
        Permission.downloadsRequest,
      });

      expect(actions, contains(TrackAction.cancelDownload));
      expect(actions, isNot(contains(TrackAction.reprioritise)));
      expect(actions, isNot(contains(TrackAction.download)));
      expect(actions, isNot(contains(TrackAction.retryDownload)));
      expect(actions, isNot(contains(TrackAction.choosePick)));
    });

    test(
      'addToPlaylist, like/unlike, goToAlbum y goToArtist están siempre disponibles',
      () {
        for (final Availability availability in Availability.values) {
          final TrackListItem item = _item(availability: availability);
          final List<TrackAction> actions = trackActionsFor(item, const {});

          expect(actions, contains(TrackAction.addToPlaylist));
          expect(actions, contains(TrackAction.goToAlbum));
          expect(actions, contains(TrackAction.goToArtist));
          expect(
            actions.contains(TrackAction.like) ||
                actions.contains(TrackAction.unlike),
            isTrue,
          );
        }
      },
    );

    test(
      'like se ofrece si no está marcada como favorita, unlike si lo está',
      () {
        final TrackListItem notLiked = _item(
          availability: Availability.available,
          isLiked: false,
        );
        final TrackListItem liked = _item(
          availability: Availability.available,
          isLiked: true,
        );

        expect(trackActionsFor(notLiked, const {}), contains(TrackAction.like));
        expect(
          trackActionsFor(notLiked, const {}),
          isNot(contains(TrackAction.unlike)),
        );
        expect(trackActionsFor(liked, const {}), contains(TrackAction.unlike));
        expect(
          trackActionsFor(liked, const {}),
          isNot(contains(TrackAction.like)),
        );
      },
    );
  });

  group('pista sin album (ADR-0020 §1.1)', () {
    const Track sinAlbum = Track(
      id: 'rs-1',
      title: 'Solo Single',
      artistId: 'artist-1',
      artistName: 'AC/DC',
      albumId: null,
      albumName: null,
      duration: Duration(minutes: 3),
      artworkId: 'rs-1',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'variant-rs-1',
    );

    TrackListItem itemOf(Track track) => TrackListItem(
      track: track,
      artwork: const Artwork(id: 'rs-1'),
      availability: Availability.available,
      playbackState: PlaybackState.idle,
      duration: track.duration,
      availableActions: const <TrackAction>[],
    );

    test('no ofrece goToAlbum pero si goToArtist', () {
      final List<TrackAction> actions = trackActionsFor(
        itemOf(sinAlbum),
        const {},
      );
      expect(actions, isNot(contains(TrackAction.goToAlbum)));
      expect(actions, contains(TrackAction.goToArtist));
    });

    test('con album si ofrece goToAlbum', () {
      final List<TrackAction> actions = trackActionsFor(
        itemOf(sinAlbum.copyWith(albumId: 'album-1', albumName: 'Un Album')),
        const {},
      );
      expect(actions, contains(TrackAction.goToAlbum));
    });

    test('artistAndAlbumLabel: solo artista sin album, "A · B" con album', () {
      expect(sinAlbum.artistAndAlbumLabel, 'AC/DC');
      expect(
        sinAlbum.copyWith(albumName: 'Un Album').artistAndAlbumLabel,
        'AC/DC · Un Album',
      );
    });
  });
}
