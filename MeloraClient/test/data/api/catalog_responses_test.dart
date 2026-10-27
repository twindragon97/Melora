// Pruebas de parseo de `catalog_responses.dart` (M6 §4, §7 paso 7): cada
// modelo lee exactamente lo que manda `catalog.py`, campo por campo. Las
// filas (`TrackListItemResponse`) son las mismas en la página de álbum
// (`AlbumPage`; su cabecera se prueba en `album_page_test.dart`). Sin `dio`
// de por medio: solo `fromJson` sobre `Map<String, dynamic>` a mano.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

/// Una fila completa, con todos los campos rellenos, tal como la construye
/// `catalog.py:_track_list_item_body`.
Map<String, dynamic> _fullRowJson() {
  return <String, dynamic>{
    'item_id': '1-1',
    'position': 1,
    'track': <String, dynamic>{
      'id': 'track-1',
      'title': 'Test Track',
      'artists': <Map<String, dynamic>>[
        <String, dynamic>{
          'artist_id': 'artist-1',
          'name': 'Test Artist',
          'role': 'primary',
          'position': 0,
        },
      ],
      'album': <String, dynamic>{
        'album_id': 'album-1',
        'title': 'Test Album',
        'artwork': null,
      },
      'duration_ms': 210000,
      'isrc': null,
      'variant': <String, dynamic>{
        'version_type': 'original',
        'explicitness': 'explicit',
        'version_label': null,
        'remaster_year': null,
        'is_official_audio': true,
      },
      'variant_key': 'sha1-fixture',
      'availability': 'metadata_only',
      'artwork': null,
    },
    'user_state': <String, dynamic>{
      'is_liked': false,
      'in_library': false,
      'added_at': null,
    },
    'availability': 'not_available',
    'playback_state': 'idle',
    'download_progress': null,
    'pick_ref': null,
    'failure': null,
    'available_actions': <String>[],
  };
}

/// La fila completa, pero con un `download_progress` concreto. M6 lo manda
/// siempre `null`, así que este ayudante es la única forma de recorrer ese
/// mapeo antes de M13.
Map<String, dynamic> _rowWithProgress(Map<String, dynamic> progress) {
  return _fullRowJson()..['download_progress'] = progress;
}

TrackListItemResponse _parse(Map<String, dynamic> row) =>
    TrackListItemResponse.fromJson(row);

void main() {
  group('TrackListItemResponse.fromJson: fila completa', () {
    test('parsea todos los campos, incluidos los siempre-nulos', () {
      final TrackListItemResponse item = _parse(_fullRowJson());

      expect(item.itemId, '1-1');
      expect(item.position, 1);
      expect(item.availability, Availability.notAvailable);
      expect(item.playbackState, PlaybackState.idle);
      expect(item.downloadProgress, isNull);
      expect(item.pickRef, isNull);
      expect(item.failure, isNull);
      expect(item.availableActions, isEmpty);
      expect(item.userState.isLiked, isFalse);
      expect(item.userState.inLibrary, isFalse);
      expect(item.userState.addedAt, isNull);

      final TrackResponse track = item.track;
      expect(track.id, 'track-1');
      expect(track.title, 'Test Track');
      expect(track.artists, hasLength(1));
      expect(track.artists.single.artistId, 'artist-1');
      expect(track.artists.single.role, 'primary');
      expect(track.album?.albumId, 'album-1');
      expect(track.durationMs, 210000);
      expect(track.isrc, isNull);
      expect(track.variant.versionType, 'original');
      expect(track.variant.explicitness, 'explicit');
      expect(track.variant.isOfficialAudio, isTrue);
      expect(track.variantKey, 'sha1-fixture');
      expect(track.availability, SharedTrackAvailability.metadataOnly);
      expect(track.artwork, isNull);
    });
  });

  group(
    'ArtistDetailResponse.fromJson: follow_artist / user_state (M10 C9)',
    () {
      Map<String, dynamic> artistJson() => <String, dynamic>{
        'id': 'artist-1',
        'name': 'Test Artist',
        'albums': <dynamic>[],
      };

      test(
        'sin los campos aditivos -> no se puede seguir y no está seguido',
        () {
          final ArtistDetailResponse response = ArtistDetailResponse.fromJson(
            artistJson(),
          );
          expect(response.canFollowArtist, isFalse);
          expect(response.isFollowed, isFalse);
        },
      );

      test(
        'con `follow_artist` e `is_followed: true` -> los dos verdaderos',
        () {
          final Map<String, dynamic> json = artistJson()
            ..['available_actions'] = <String>['follow_artist']
            ..['user_state'] = <String, dynamic>{
              'is_followed': true,
              'followed_at': '2026-10-17T10:00:00Z',
            };
          final ArtistDetailResponse response = ArtistDetailResponse.fromJson(
            json,
          );
          expect(response.canFollowArtist, isTrue);
          expect(response.isFollowed, isTrue);
        },
      );

      test('acción desconocida o formas raras -> se ignoran sin lanzar', () {
        final Map<String, dynamic> json = artistJson()
          ..['available_actions'] = <String>['save_album']
          ..['user_state'] = 'no soy un objeto';
        final ArtistDetailResponse response = ArtistDetailResponse.fromJson(
          json,
        );
        expect(response.canFollowArtist, isFalse);
        expect(response.isFollowed, isFalse);
      });
    },
  );

  group('fallo claro en campos requeridos', () {
    test('falta un campo requerido en la fila -> lanza', () {
      final Map<String, dynamic> json = _fullRowJson()..remove('item_id');
      expect(() => _parse(json), throwsFormatException);
    });

    test('un campo requerido llega con otro tipo -> lanza', () {
      final Map<String, dynamic> json = _fullRowJson();
      json['position'] = 'primera'; // no es entero
      expect(() => _parse(json), throwsFormatException);
    });

    test('un campo requerido anidado (track.id) roto -> lanza', () {
      final Map<String, dynamic> json = _fullRowJson();
      (json['track'] as Map<String, dynamic>).remove('id');
      expect(() => _parse(json), throwsFormatException);
    });

    test('falta user_state -> lanza, sin objeto a medias', () {
      final Map<String, dynamic> json = _fullRowJson()..remove('user_state');
      expect(() => _parse(json), throwsFormatException);
    });
  });

  group('track.album opcional (ADR-0020 §1.1)', () {
    Map<String, dynamic> trackJsonOf(Map<String, dynamic> row) =>
        row['track'] as Map<String, dynamic>;

    test('"album": null -> pista sin album, no lanza', () {
      final Map<String, dynamic> json = _fullRowJson();
      trackJsonOf(json)['album'] = null;

      final TrackResponse track = _parse(json).track;
      expect(track.album, isNull);
      expect(track.id, 'track-1');
    });

    test('"album" ausente -> pista sin album', () {
      final Map<String, dynamic> json = _fullRowJson();
      trackJsonOf(json).remove('album');

      expect(_parse(json).track.album, isNull);
    });

    test('"album" presente pero roto (sin album_id) sigue siendo error', () {
      final Map<String, dynamic> json = _fullRowJson();
      trackJsonOf(json)['album'] = <String, dynamic>{'title': 'Sin id'};

      expect(() => _parse(json), throwsFormatException);
    });

    test('"album" con otro tipo (texto) sigue siendo error', () {
      final Map<String, dynamic> json = _fullRowJson();
      trackJsonOf(json)['album'] = 'album-1';

      expect(() => _parse(json), throwsFormatException);
    });
  });

  group('Availability desconocida en la fila (§10.2)', () {
    test('un valor no reconocido cae a notAvailable, nunca a available', () {
      final Map<String, dynamic> json = _fullRowJson();
      json['availability'] = 'some_future_state';

      expect(_parse(json).availability, Availability.notAvailable);
    });
  });

  group(
    'available_actions[]: conocidas sobreviven, desconocidas se ignoran',
    () {
      test('mezcla de acciones conocidas y una desconocida', () {
        final Map<String, dynamic> json = _fullRowJson();
        json['available_actions'] = <String>[
          'download',
          'a_future_action_this_client_does_not_know',
          'like',
        ];

        expect(_parse(json).availableActions, <TrackAction>[
          TrackAction.download,
          TrackAction.like,
        ]);
      });
    },
  );

  group('SharedTrackAvailability (track.availability, ADR-0011 §8)', () {
    test('un valor no reconocido cae a unavailable, nunca a available', () {
      final Map<String, dynamic> json = _fullRowJson();
      (json['track'] as Map<String, dynamic>)['availability'] = 'something_new';

      expect(
        _parse(json).track.availability,
        SharedTrackAvailability.unavailable,
      );
    });
  });

  group('ArtistListResponse: la sorpresa de contrato de esta tarea', () {
    test(
      'el item de la lista no trae artwork (solo id/name/disambiguation)',
      () {
        final ArtistListResponse response = ArtistListResponse.fromJson(
          <String, dynamic>{
            'items': <Map<String, dynamic>>[
              <String, dynamic>{
                'id': 'artist-1',
                'name': 'Test Artist',
                'disambiguation': null,
              },
            ],
            'next_cursor': 'opaque-cursor-1',
          },
        );

        expect(response.items.single.id, 'artist-1');
        expect(response.items.single.name, 'Test Artist');
        expect(response.nextCursor, 'opaque-cursor-1');
      },
    );

    test('falta items -> lanza', () {
      expect(
        () =>
            ArtistListResponse.fromJson(<String, dynamic>{'next_cursor': null}),
        throwsFormatException,
      );
    });
  });

  group('ArtistDetailResponse', () {
    test('parsea id/name/disambiguation y la discografía', () {
      final ArtistDetailResponse response = ArtistDetailResponse.fromJson(
        <String, dynamic>{
          'id': 'artist-1',
          'name': 'Test Artist',
          'disambiguation': 'the band',
          'albums': <Map<String, dynamic>>[
            <String, dynamic>{
              'id': 'album-1',
              'title': 'Test Album',
              'release_date': '2019-01-01',
              'release_type': 'ep',
              'edition': 'standard',
              'total_tracks': 4,
              'artwork': null,
            },
          ],
        },
      );

      expect(response.disambiguation, 'the band');
      expect(response.albums.single.releaseType, 'ep');
      expect(response.albums.single.totalTracks, 4);
    });
  });
  group('download_progress (ADR-0011 §10.7)', () {
    test('se leen los nombres del **contrato**, no los del modelo', () {
      // Los cinco nombres de §10.7 son progress_percent, downloaded_bytes,
      // total_bytes, speed_bytes_per_second y eta_seconds. Dos no coinciden
      // con los del `DownloadProgress` de dominio, y leer los del modelo no
      // fallaba: dejaba esos dos a null, que §10.7 considera un valor
      // legítimo. En M13 eso habría sido una barra indeterminada y sin
      // velocidad en todas las descargas.
      final DownloadProgress? progreso = _parse(
        _rowWithProgress(<String, dynamic>{
          'progress_percent': 42.5,
          'downloaded_bytes': 1234567,
          'total_bytes': 2930000,
          'speed_bytes_per_second': 180000,
          'eta_seconds': 9,
        }),
      ).downloadProgress;

      expect(progreso, isNotNull);
      // El contrato manda 0-100; el dominio guarda la fracción 0-1.
      expect(progreso!.percent, closeTo(0.425, 1e-9));
      expect(progreso.downloadedBytes, 1234567);
      expect(progreso.totalBytes, 2930000);
      expect(progreso.bytesPerSecond, 180000);
      expect(progreso.etaSeconds, 9);
    });

    test('los nombres del modelo de dominio NO se aceptan', () {
      // El complemento del anterior: un cuerpo con `percent` y
      // `bytes_per_second` no es contrato válido y no debe colarse como si
      // lo fuera.
      final DownloadProgress? progreso = _parse(
        _rowWithProgress(<String, dynamic>{
          'percent': 42.5,
          'bytes_per_second': 180000,
        }),
      ).downloadProgress;

      expect(progreso, isNotNull, reason: 'el objeto existe aunque esté vacío');
      expect(progreso!.percent, isNull);
      expect(progreso.bytesPerSecond, isNull);
    });

    test('la escala del contrato es 0-100: 50 se guarda como la mitad', () {
      final DownloadProgress? progreso = _parse(
        _rowWithProgress(<String, dynamic>{
          'progress_percent': 50,
          'downloaded_bytes': 5,
        }),
      ).downloadProgress;

      expect(progreso!.percent, 0.5);
    });

    test('un porcentaje no finito o fuera de rango no revienta ni se pinta', () {
      // `1e400` llega de jsonDecode como infinito; `(percent * 100).round()` en
      // la fila lanzaría.
      expect(
        _parse(
          _rowWithProgress(<String, dynamic>{
            'progress_percent': double.infinity,
          }),
        ).downloadProgress!.percent,
        isNull,
      );
      expect(
        _parse(
          _rowWithProgress(<String, dynamic>{'progress_percent': 250}),
        ).downloadProgress!.percent,
        1.0,
      );
    });
  });

  group('TrackListItemResponse.assetId (campo audio en la fila, ADR-0011 '
      '§7.1, P7 M17)', () {
    test('audio: {asset_id: "..."} expone el asset', () {
      final TrackListItemResponse item = TrackListItemResponse.fromJson(
        _itemJsonWithAudio(<String, dynamic>{'asset_id': 'asset-42'}),
      );
      expect(item.assetId, 'asset-42');
    });

    test('audio: null -> assetId null, sin lanzar', () {
      final TrackListItemResponse item = TrackListItemResponse.fromJson(
        _itemJsonWithAudio(null),
      );
      expect(item.assetId, isNull);
    });

    test('audio ausente del todo -> assetId null, sin lanzar', () {
      final TrackListItemResponse item = TrackListItemResponse.fromJson(
        _itemJsonWithAudio(null, includeKey: false),
      );
      expect(item.assetId, isNull);
    });

    test('audio con forma malformada (no es un objeto) -> assetId null', () {
      final TrackListItemResponse item = TrackListItemResponse.fromJson(
        _itemJsonWithAudio('no-es-un-objeto'),
      );
      expect(item.assetId, isNull);
    });

    test('audio sin asset_id de texto -> assetId null, sin lanzar', () {
      final TrackListItemResponse item = TrackListItemResponse.fromJson(
        _itemJsonWithAudio(<String, dynamic>{'asset_id': 42}),
      );
      expect(item.assetId, isNull);
    });
  });

  group(
    'TrackListItemResponse.measuredDurationMs (audio.duration_ms, D-126)',
    () {
      test('audio con duration_ms expone la duración medida del fichero', () {
        final TrackListItemResponse item = TrackListItemResponse.fromJson(
          _itemJsonWithAudio(<String, dynamic>{
            'asset_id': 'asset-42',
            'duration_ms': 208409,
          }),
        );
        expect(item.measuredDurationMs, 208409);
      });

      test('audio: null -> measuredDurationMs null, sin lanzar', () {
        final TrackListItemResponse item = TrackListItemResponse.fromJson(
          _itemJsonWithAudio(null),
        );
        expect(item.measuredDurationMs, isNull);
      });

      test('audio sin duration_ms -> measuredDurationMs null', () {
        final TrackListItemResponse item = TrackListItemResponse.fromJson(
          _itemJsonWithAudio(<String, dynamic>{'asset_id': 'asset-42'}),
        );
        expect(item.measuredDurationMs, isNull);
      });

      test('audio con duration_ms que no es entero -> measuredDurationMs '
          'null, sin lanzar', () {
        final TrackListItemResponse item = TrackListItemResponse.fromJson(
          _itemJsonWithAudio(<String, dynamic>{
            'asset_id': 'asset-42',
            'duration_ms': 'no-es-un-numero',
          }),
        );
        expect(item.measuredDurationMs, isNull);
      });
    },
  );
}

/// La fila suelta de `_fullRowJson()`, con el campo `audio` que esa
/// fila no trae (es anterior a P7) puesto a mano **en la fila**, no en
/// `track` -- es ahí donde lo manda el servidor (ADR-0011 §7.1).
/// `includeKey: false` simula el servidor que ni siquiera manda la clave.
Map<String, dynamic> _itemJsonWithAudio(
  Object? audio, {
  bool includeKey = true,
}) {
  final Map<String, dynamic> item = _fullRowJson();
  if (includeKey) {
    item['audio'] = audio;
  } else {
    item.remove('audio');
  }
  return item;
}
