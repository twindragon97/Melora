/// Almacén de carátulas por `artwork_id` (m27-artwork §3.2, C2a).
///
/// Solo memoria. Guarda la última versión conocida de cada [ServerArtwork] y
/// no retrocede al fusionar. No guarda `inherited`: eso va con la fila que
/// contiene la referencia.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/server_artwork.dart';
import 'session_ending.dart';

class ArtworkStore extends Notifier<Map<String, ServerArtwork>> {
  /// Ids del más antiguo al más reciente en uso. Es aparte del estado porque
  /// leer una carátula no debe reconstruir a nadie.
  final List<String> _usage = <String>[];

  @override
  Map<String, ServerArtwork> build() {
    // Medido con riverpod 3.3.2: `invalidate` vuelve a ejecutar `build` sobre
    // la misma instancia del notifier (no la recrea), así que el orden de uso
    // de la sesión anterior sobreviviría sin este `clear`.
    _usage.clear();
    _epoch++;
    return const <String, ServerArtwork>{};
  }

  /// Cuenta las reconstrucciones del almacén (cada cierre de sesión). Quien
  /// pide algo por red lee [epoch] antes y fusiona con [mergeAllIfEpoch]: una
  /// respuesta que llega tras el cierre es del usuario anterior y, como el
  /// notifier sobrevive a `invalidate`, se colaría en el del siguiente.
  int _epoch = 0;

  int get epoch {
    // Fuerza la reconstrucción perezosa pendiente, como mergeAllIfEpoch.
    state;
    return _epoch;
  }

  /// Como [mergeAll], pero descarta [incoming] si el almacén se reconstruyó
  /// desde que se leyó [expectedEpoch]. Devuelve si fusionó.
  bool mergeAllIfEpoch(int expectedEpoch, Iterable<ServerArtwork> incoming) {
    // `invalidate` reconstruye de forma perezosa: leer `state` ejecuta antes la
    // reconstrucción pendiente (y con ella el incremento de [_epoch]).
    state;
    if (expectedEpoch != _epoch || ref.read(sessionEndingProvider)) {
      return false;
    }
    mergeAll(incoming);
    return true;
  }

  /// Lectura síncrona; `null` si el id no se conoce. No cuenta como uso.
  ServerArtwork? lookup(String artworkId) => state[artworkId];

  /// Marca [artworkId] como usada ahora (para ordenar [pendingIds]).
  void touch(String artworkId) {
    if (!state.containsKey(artworkId)) return;
    _usage
      ..remove(artworkId)
      ..add(artworkId);
  }

  /// Fusiona una carátula recibida; cuenta como uso.
  void merge(ServerArtwork incoming) => mergeAll(<ServerArtwork>[incoming]);

  void mergeAll(Iterable<ServerArtwork> incoming) {
    // CF14: con el cierre en curso las carátulas que llegan son del usuario que
    // sale y no deben volver a llenar el almacén.
    if (ref.read(sessionEndingProvider)) return;
    final Map<String, ServerArtwork> next = Map<String, ServerArtwork>.of(
      state,
    );
    bool changed = false;
    for (final ServerArtwork artwork in incoming) {
      final ServerArtwork? known = next[artwork.artworkId];
      final ServerArtwork merged = known == null
          ? artwork
          : mergeArtwork(known, artwork);
      _usage
        ..remove(artwork.artworkId)
        ..add(artwork.artworkId);
      if (known != merged) {
        next[artwork.artworkId] = merged;
        changed = true;
      }
    }
    if (changed) state = next;
  }

  /// Hasta [limit] ids en `pending`, del uso más reciente al más antiguo.
  List<String> pendingIds(int limit) {
    final List<String> ids = <String>[];
    for (final String id in _usage.reversed) {
      if (ids.length >= limit) break;
      if (state[id]?.state == ServerArtworkState.pending) ids.add(id);
    }
    return ids;
  }
}

/// Reglas de fusión (m27-artwork §3.2):
/// - `pending` nunca pisa un estado definitivo (`available`/`unavailable`);
///   un definitivo sí pisa a `pending` y al otro definitivo, porque es
///   lo último que sabe el servidor.
/// - un `blurhash` conocido no se borra con una respuesta sin él.
/// - la URL y la caducidad se renuevan solo con una URL nueva que no caduque
///   antes que la guardada; `unavailable` no tiene URL.
ServerArtwork mergeArtwork(ServerArtwork known, ServerArtwork incoming) {
  final bool knownIsFinal = known.state != ServerArtworkState.pending;
  final bool incomingIsPending = incoming.state == ServerArtworkState.pending;
  final ServerArtworkState state = knownIsFinal && incomingIsPending
      ? known.state
      : incoming.state;

  final String? blurhash = incoming.blurhash ?? known.blurhash;

  String? urlTemplate = known.urlTemplate;
  DateTime? expiresAt = known.expiresAt;
  if (state == ServerArtworkState.unavailable) {
    urlTemplate = null;
    expiresAt = null;
  } else if (incoming.urlTemplate != null && _isNotOlder(incoming, known)) {
    urlTemplate = incoming.urlTemplate;
    expiresAt = incoming.expiresAt;
  }

  return ServerArtwork(
    artworkId: known.artworkId,
    state: state,
    blurhash: blurhash,
    urlTemplate: urlTemplate,
    expiresAt: expiresAt,
  );
}

bool _isNotOlder(ServerArtwork incoming, ServerArtwork known) {
  final DateTime? incomingExpiry = incoming.expiresAt;
  final DateTime? knownExpiry = known.expiresAt;
  if (incomingExpiry == null || knownExpiry == null) return true;
  return !incomingExpiry.isBefore(knownExpiry);
}

final NotifierProvider<ArtworkStore, Map<String, ServerArtwork>>
artworkStoreProvider =
    NotifierProvider<ArtworkStore, Map<String, ServerArtwork>>(
      ArtworkStore.new,
    );
