// Pruebas de parseo de `catalog_responses.dart` (M6 §4, §7 paso 7): cada
// modelo lee exactamente lo que manda `catalog.py`, campo por campo,
// incluidos los que M6 siempre deja `null`/vacío. Sin `dio` de por medio:
// solo `fromJson` sobre `Map<String, dynamic>` a mano, igual que
// `bootstrap_response.dart`/`session_list_response.dart`.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

/// Cuerpo `200` completo de `GET /api/v1/albums/{album_id}`, con todos los
/// campos rellenos (incluidos los que M6 siempre manda vacíos/`null`), tal
/// como los construye `catalog.py:_album_detail_body`.
Map<String, dynamic> _fullAlbumDetailJson() {
  return <String, dynamic>{
    'id': 'album-1',
    'title': 'Test Album',
    'primary_artist_id': 'artist-1',
    'primary_artist_name': 'Artista de Prueba',
    'release_date': '2020-05-15',
    'release_type': 'album',
    'edition': 'standard',
    'total_tracks': 1,
    'artwork': null,
    'items': <Map<String, dynamic>>[
      <String, dynamic>{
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
      },
    ],
    'track_list': <String, dynamic>{
      'kind': 'album',
      'id': 'album-1',
      'supports_bulk_download': false,
      'revision': null,
    },
    'download_summary': <String, dynamic>{
      'total': 1,
      'available': 0,
      'downloading': 0,
      'queued': 0,
      'needs_pick': 0,
      'failed': 0,
      'cancelled': 0,
    },
  };
}

/// El cuerpo completo, pero con un `download_progress` concreto en su única
/// fila. M6 lo manda siempre `null`, así que este ayudante es la única forma
/// de recorrer ese mapeo antes de M13.
Map<String, dynamic> _albumBodyWithProgress(Map<String, dynamic> progress) {
  final Map<String, dynamic> cuerpo = _fullAlbumDetailJson();
  final List<dynamic> items = cuerpo['items'] as List<dynamic>;
  (items.first as Map<String, dynamic>)['download_progress'] = progress;
  return cuerpo;
}

void main() {
  group('AlbumDetailResponse.fromJson: cuerpo completo', () {
    test('parsea todos los campos, incluidos los siempre-nulos', () {
      final AlbumDetailResponse response = AlbumDetailResponse.fromJson(
        _fullAlbumDetailJson(),
      );

      expect(response.id, 'album-1');
      expect(response.title, 'Test Album');
      expect(response.primaryArtistId, 'artist-1');
      expect(response.releaseDate, DateTime.utc(2020, 5, 15));
      expect(response.releaseType, 'album');
      expect(response.edition, 'standard');
      expect(response.totalTracks, 1);
      // D-98: sin carátulas en M6, y el modelo lo conserva como campo.
      expect(response.artwork, isNull);

      expect(response.items, hasLength(1));
      final TrackListItemResponse item = response.items.single;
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

      expect(response.trackList.kind, 'album');
      expect(response.trackList.supportsBulkDownload, isFalse);
      expect(response.trackList.revision, isNull);

      expect(response.downloadSummary.total, 1);
      expect(response.downloadSummary.cancelled, 0);
    });
  });

  group('AlbumDetailResponse.fromJson: save_album / user_state (M10 C8)', () {
    test(
      'sin los campos aditivos -> no se puede guardar y no está guardado',
      () {
        final AlbumDetailResponse response = AlbumDetailResponse.fromJson(
          _fullAlbumDetailJson(),
        );
        expect(response.canSaveAlbum, isFalse);
        expect(response.isSaved, isFalse);
      },
    );

    test('con `save_album` y `is_saved: true` -> los dos verdaderos', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson()
        ..['available_actions'] = <String>['save_album']
        ..['user_state'] = <String, dynamic>{
          'is_saved': true,
          'saved_at': '2026-10-17T10:00:00Z',
        };
      final AlbumDetailResponse response = AlbumDetailResponse.fromJson(json);
      expect(response.canSaveAlbum, isTrue);
      expect(response.isSaved, isTrue);
    });

    test('acción desconocida o formas raras -> se ignoran sin lanzar', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson()
        ..['available_actions'] = <String>['follow_artist']
        ..['user_state'] = 'no soy un objeto';
      final AlbumDetailResponse response = AlbumDetailResponse.fromJson(json);
      expect(response.canSaveAlbum, isFalse);
      expect(response.isSaved, isFalse);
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
    test('falta un campo requerido en la raíz -> lanza', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson()..remove('id');
      expect(() => AlbumDetailResponse.fromJson(json), throwsFormatException);
    });

    test('un campo requerido llega con otro tipo -> lanza', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      json['title'] = 42; // no es texto
      expect(() => AlbumDetailResponse.fromJson(json), throwsFormatException);
    });

    test('un campo requerido anidado (item.track.id) roto -> lanza', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      final List<dynamic> items = json['items'] as List<dynamic>;
      final Map<String, dynamic> firstItem =
          items.first as Map<String, dynamic>;
      final Map<String, dynamic> track =
          firstItem['track'] as Map<String, dynamic>;
      track.remove('id');
      expect(() => AlbumDetailResponse.fromJson(json), throwsFormatException);
    });

    test(
      'no produce un objeto a medias: no hay valor parcial que capturar',
      () {
        final Map<String, dynamic> json = _fullAlbumDetailJson()
          ..remove('download_summary');
        // El fallo debe ocurrir dentro de `fromJson`, antes de devolver nada:
        // no hay forma de obtener un `AlbumDetailResponse` con
        // `downloadSummary` a medio construir.
        expect(() => AlbumDetailResponse.fromJson(json), throwsFormatException);
      },
    );
  });

  group('track.album opcional (ADR-0020 §1.1)', () {
    Map<String, dynamic> trackJsonOf(Map<String, dynamic> body) {
      final Map<String, dynamic> item =
          (body['items'] as List<dynamic>).first as Map<String, dynamic>;
      return item['track'] as Map<String, dynamic>;
    }

    test('"album": null -> pista sin album, no lanza', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      trackJsonOf(json)['album'] = null;

      final TrackResponse track = AlbumDetailResponse.fromJson(
        json,
      ).items.single.track;
      expect(track.album, isNull);
      expect(track.id, 'track-1');
    });

    test('"album" ausente -> pista sin album', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      trackJsonOf(json).remove('album');

      final TrackResponse track = AlbumDetailResponse.fromJson(
        json,
      ).items.single.track;
      expect(track.album, isNull);
    });

    test('"album" presente pero roto (sin album_id) sigue siendo error', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      trackJsonOf(json)['album'] = <String, dynamic>{'title': 'Sin id'};

      expect(() => AlbumDetailResponse.fromJson(json), throwsFormatException);
    });

    test('"album" con otro tipo (texto) sigue siendo error', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      trackJsonOf(json)['album'] = 'album-1';

      expect(() => AlbumDetailResponse.fromJson(json), throwsFormatException);
    });
  });

  group('Availability desconocida en la fila (§10.2)', () {
    test('un valor no reconocido cae a notAvailable, nunca a available', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      final Map<String, dynamic> item =
          (json['items'] as List<dynamic>).first as Map<String, dynamic>;
      item['availability'] = 'some_future_state';

      final AlbumDetailResponse response = AlbumDetailResponse.fromJson(json);
      expect(response.items.single.availability, Availability.notAvailable);
    });
  });

  group(
    'available_actions[]: conocidas sobreviven, desconocidas se ignoran',
    () {
      test('mezcla de acciones conocidas y una desconocida', () {
        final Map<String, dynamic> json = _fullAlbumDetailJson();
        final Map<String, dynamic> item =
            (json['items'] as List<dynamic>).first as Map<String, dynamic>;
        item['available_actions'] = <String>[
          'download',
          'a_future_action_this_client_does_not_know',
          'like',
        ];

        final AlbumDetailResponse response = AlbumDetailResponse.fromJson(json);
        expect(response.items.single.availableActions, <TrackAction>[
          TrackAction.download,
          TrackAction.like,
        ]);
      });
    },
  );

  group('SharedTrackAvailability (track.availability, ADR-0011 §8)', () {
    test('un valor no reconocido cae a unavailable, nunca a available', () {
      final Map<String, dynamic> json = _fullAlbumDetailJson();
      final Map<String, dynamic> item =
          (json['items'] as List<dynamic>).first as Map<String, dynamic>;
      final Map<String, dynamic> track = item['track'] as Map<String, dynamic>;
      track['availability'] = 'something_new';

      final AlbumDetailResponse response = AlbumDetailResponse.fromJson(json);
      expect(
        response.items.single.track.availability,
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
      final Map<String, dynamic> cuerpo =
          _albumBodyWithProgress(<String, dynamic>{
            'progress_percent': 42.5,
            'downloaded_bytes': 1234567,
            'total_bytes': 2930000,
            'speed_bytes_per_second': 180000,
            'eta_seconds': 9,
          });

      final AlbumDetailResponse album = AlbumDetailResponse.fromJson(cuerpo);
      final DownloadProgress? progreso = album.items.first.downloadProgress;

      expect(progreso, isNotNull);
      // El contrato manda 0-100; el dominio guarda la fracción 0-1.
      expect(progreso!.percent, closeTo(0.425, 1e-9));
      expect(progreso.downloadedBytes, 1234567);
      expect(progreso.totalBytes, 2930000);
      expect(progreso.bytesPerSecond, 180000);
      expect(progreso.etaSeconds, 9);
    });

    test('los nombres del modelo de dominio NO se aceptan', () {
      // El complemento del anterior: si alguien volviera a los nombres del
      // modelo, el caso de arriba fallaría, pero este deja claro por qué --
      // un cuerpo con `percent` y `bytes_per_second` no es contrato válido y
      // no debe colarse como si lo fuera.
      final Map<String, dynamic> cuerpo = _albumBodyWithProgress(
        <String, dynamic>{'percent': 42.5, 'bytes_per_second': 180000},
      );

      final AlbumDetailResponse album = AlbumDetailResponse.fromJson(cuerpo);
      final DownloadProgress? progreso = album.items.first.downloadProgress;

      expect(progreso, isNotNull, reason: 'el objeto existe aunque esté vacío');
      expect(progreso!.percent, isNull);
      expect(progreso.bytesPerSecond, isNull);
    });

    test('la escala del contrato es 0-100: 50 se guarda como la mitad', () {
      final Map<String, dynamic> cuerpo = _albumBodyWithProgress(
        <String, dynamic>{'progress_percent': 50, 'downloaded_bytes': 5},
      );

      final DownloadProgress? progreso = AlbumDetailResponse.fromJson(
        cuerpo,
      ).items.first.downloadProgress;

      expect(progreso!.percent, 0.5);
    });

    test('un porcentaje no finito o fuera de rango no revienta ni se pinta', () {
      // `1e400` llega de jsonDecode como infinito; `(percent * 100).round()` en
      // la fila lanzaría.
      final Map<String, dynamic> infinito = _albumBodyWithProgress(
        <String, dynamic>{'progress_percent': double.infinity},
      );
      final Map<String, dynamic> pasado = _albumBodyWithProgress(
        <String, dynamic>{'progress_percent': 250},
      );

      expect(
        AlbumDetailResponse.fromJson(infinito).items.first.downloadProgress!
            .percent,
        isNull,
      );
      expect(
        AlbumDetailResponse.fromJson(pasado).items.first.downloadProgress!
            .percent,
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

/// La fila suelta de `_fullAlbumDetailJson()`, con el campo `audio` que esa
/// fixture no trae (es anterior a P7) puesto a mano **en la fila**, no en
/// `track` -- es ahí donde lo manda el servidor (ADR-0011 §7.1).
/// `includeKey: false` simula el servidor que ni siquiera manda la clave.
Map<String, dynamic> _itemJsonWithAudio(
  Object? audio, {
  bool includeKey = true,
}) {
  final Map<String, dynamic> cuerpo = _fullAlbumDetailJson();
  final Map<String, dynamic> item = Map<String, dynamic>.from(
    (cuerpo['items'] as List<dynamic>).first as Map<String, dynamic>,
  );
  if (includeKey) {
    item['audio'] = audio;
  } else {
    item.remove('audio');
  }
  return item;
}
