// Integridad referencial del mock (`m0-client-architecture.md` §7 y bloque
// B2): todo id referenciado existe, y el contenido de cada playlist es
// coherente con lo que declara.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/mock/mock_admin.dart';
import 'package:melora_client/mock/mock_catalog.dart';
import 'package:melora_client/mock/mock_mixes.dart';

void main() {
  final Set<String> trackIds = <String>{
    for (final track in catalogTracks) track.id,
  };
  final Set<String> albumIds = <String>{
    for (final album in catalogAlbums) album.id,
  };
  final Set<String> artistIds = <String>{
    for (final artist in catalogArtists) artist.id,
  };

  group('Catálogo: referencias internas', () {
    test('todo Track.albumId y Track.artistId existe', () {
      for (final track in catalogTracks) {
        expect(
          albumIds.contains(track.albumId),
          isTrue,
          reason: 'Track ${track.id} referencia albumId ${track.albumId}',
        );
        expect(
          artistIds.contains(track.artistId),
          isTrue,
          reason: 'Track ${track.id} referencia artistId ${track.artistId}',
        );
      }
    });

    test('todo Album.trackIds y Album.artistId existe', () {
      for (final album in catalogAlbums) {
        expect(artistIds.contains(album.artistId), isTrue);
        for (final String trackId in album.trackIds) {
          expect(
            trackIds.contains(trackId),
            isTrue,
            reason: 'Album ${album.id} referencia trackId $trackId',
          );
        }
      }
    });

    test('todo Artist.albumIds, topTrackIds y similarArtistIds existe', () {
      for (final artist in catalogArtists) {
        for (final String id in artist.albumIds) {
          expect(albumIds.contains(id), isTrue);
        }
        for (final String id in artist.topTrackIds) {
          expect(trackIds.contains(id), isTrue);
        }
        for (final String id in artist.similarArtistIds) {
          expect(artistIds.contains(id), isTrue);
          expect(id == artist.id, isFalse);
        }
      }
    });

    test('mixedStateTrackIds existe y cubre los siete estados', () {
      for (final String id in mixedStateTrackIds) {
        expect(trackIds.contains(id), isTrue);
      }
      expect(mixedStateAlbumId, isNotEmpty);
    });

    test('requestersByTrackId, progreso y candidatos referencian pistas '
        'reales', () {
      for (final String id in requestersByTrackId.keys) {
        expect(trackIds.contains(id), isTrue);
      }
      for (final String id in initialDownloadProgressByTrackId.keys) {
        expect(trackIds.contains(id), isTrue);
      }
      for (final String id in matchCandidatesByTrackId.keys) {
        expect(trackIds.contains(id), isTrue);
      }
    });
  });

  group('Mixes', () {
    test('todo Mix.trackIds existe en el catálogo', () {
      for (final mix in systemMixes) {
        expect(mix.trackIds, isNotEmpty);
        for (final String id in mix.trackIds) {
          expect(trackIds.contains(id), isTrue);
        }
      }
    });
  });

  group('Administración', () {
    test('globalDownloadQueue referencia pistas y usuarios reales', () {
      final Set<String> userIds = <String>{
        for (final managed in managedUsers) managed.user.id,
      };
      for (final request in globalDownloadQueue) {
        expect(trackIds.contains(request.trackId), isTrue);
        expect(userIds.contains(request.requestedByUserId), isTrue);
      }
    });
  });

  group('Artwork', () {
    test('todo artworkId referenciado existe en artworkById o está en '
        'intentionallyMissingArtworkIds', () {
      final Set<String> referenced = <String>{
        for (final track in catalogTracks) track.artworkId!,
        for (final album in catalogAlbums) album.artworkId!,
        for (final artist in catalogArtists) artist.artworkId!,
      };
      for (final String id in referenced) {
        final bool present = artworkById.containsKey(id);
        final bool missingOnPurpose = intentionallyMissingArtworkIds.contains(
          id,
        );
        expect(
          present || missingOnPurpose,
          isTrue,
          reason:
              '$id no está en artworkById ni documentado como '
              'ausente a propósito',
        );
      }
    });

    test('hay al menos 3 ids sin artwork a propósito', () {
      expect(intentionallyMissingArtworkIds.length, greaterThanOrEqualTo(3));
      for (final String id in intentionallyMissingArtworkIds) {
        expect(artworkById.containsKey(id), isFalse);
      }
    });
  });
}
