// Traducción de una fila del servidor al `TrackListItem` de dominio
// (`trackListItemFromResponse`): de ella dependen la reproducción (assetId) y
// la duración que se pinta. Cobertura que se perdió al retirar el viejo
// detalle de álbum (auditoría de la vista única, Cob-1..3).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/server_catalog_controller.dart';

import '../support/album_detail_fixture.dart';

TrackListItem _mapRow({Map<String, dynamic>? audio}) {
  final Map<String, dynamic> json = albumDetailRowJson();
  json['audio'] = audio;
  return trackListItemFromResponse(TrackListItemResponse.fromJson(json));
}

void main() {
  test('el assetId del Track viene de la fila (item.assetId), no de track '
      '(P7, M17)', () {
    final TrackListItem row = _mapRow(
      audio: <String, dynamic>{'asset_id': 'asset-42'},
    );

    expect(row.track.assetId, 'asset-42');
  });

  test('la duración medida del fichero (audio.duration_ms, D-126) gana sobre '
      'la del catálogo', () {
    // Catálogo: 200000 ms; fichero: 208409 ms, distintos a propósito.
    final TrackListItem row = _mapRow(
      audio: <String, dynamic>{'asset_id': 'asset-42', 'duration_ms': 208409},
    );

    expect(row.duration, const Duration(milliseconds: 208409));
    expect(row.track.duration, const Duration(milliseconds: 208409));
  });

  test('sin audio.duration_ms se usa la duración del catálogo', () {
    final TrackListItem withoutAudio = _mapRow();
    final TrackListItem withAudioNoDuration = _mapRow(
      audio: <String, dynamic>{'asset_id': 'asset-42'},
    );

    for (final TrackListItem row in <TrackListItem>[
      withoutAudio,
      withAudioNoDuration,
    ]) {
      expect(row.duration, const Duration(milliseconds: 200000));
      expect(row.track.duration, const Duration(milliseconds: 200000));
    }
  });
}
