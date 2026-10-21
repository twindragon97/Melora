/// Filas de la página de un artista externo que el catálogo ya conoce (M19
/// C7d, `docs/specifications/m19-realtime.md` §3, «Modelo de `departed`»,
/// regla c).
///
/// La página sale del proveedor y gasta cupo cada vez que se pide, así que no
/// se vuelve a pedir. Cuando llega una foto del canal las filas se releen con
/// `POST /catalog/track-rows/lookup` (sólo base de datos): cada fila que vuelve
/// con valor sustituye a la del proveedor. A diferencia del álbum, no hay
/// sondeo propio: sólo esta relectura.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../data/api/external_page_repository.dart';
import 'session_controller.dart';

class ExternalArtistRows extends Notifier<Map<String, TrackListItemResponse>> {
  ExternalArtistRows(this.browseId);

  final String browseId;

  /// Cada relectura sube éste: la respuesta de una anterior no pisa a la nueva.
  int _sequence = 0;

  @override
  Map<String, TrackListItemResponse> build() {
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    _sequence++;
    return const <String, TrackListItemResponse>{};
  }

  /// Un fallo conserva lo que había: la siguiente foto del canal vuelve a
  /// intentarlo.
  Future<void> reread(List<String> videoIds) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null || videoIds.isEmpty) {
      return;
    }
    final int sequence = ++_sequence;
    final ExternalPageResult<Map<String, TrackListItemResponse?>> result =
        await ref
            .read(externalPageRepositoryProvider)
            .lookupTrackRows(baseUrl: baseUrl, videoIds: videoIds);
    if (!ref.mounted || sequence != _sequence) {
      return;
    }
    if (result case ExternalPageSuccess(:final page)) {
      state = <String, TrackListItemResponse>{
        ...state,
        for (final MapEntry<String, TrackListItemResponse?> entry
            in page.entries)
          if (entry.value case final TrackListItemResponse row) entry.key: row,
      };
    }
  }
}

final externalArtistRowsProvider = NotifierProvider.autoDispose
    .family<ExternalArtistRows, Map<String, TrackListItemResponse>, String>(
      ExternalArtistRows.new,
    );
