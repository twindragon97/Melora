/// Orden de **vista** dentro de una playlist (M9 C10, D-176): por título,
/// álbum, fecha de añadido o duración, invertible.
///
/// Es sólo presentación. Nada de aquí llega al servidor y el orden guardado
/// (el que mueve el editor) no se toca: [sortedPlaylistEntries] devuelve una
/// copia.
///
/// La preferencia vive **en memoria, por playlist**, en un único mapa
/// [PlaylistViewSortController.state] para que la persistencia entre sesiones
/// (C12) pueda leerlo y escribirlo sin cambiar quién lo usa. Se vacía al cerrar
/// sesión como el resto del estado por usuario.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/playlists_repository.dart';

enum PlaylistViewSortKey {
  /// El orden guardado del servidor. Es el de partida.
  custom,
  title,
  album,
  addedAt,
  duration,
}

class PlaylistViewSort {
  const PlaylistViewSort({
    this.key = PlaylistViewSortKey.custom,
    this.descending = false,
  });

  static const PlaylistViewSort saved = PlaylistViewSort();

  final PlaylistViewSortKey key;
  final bool descending;

  @override
  bool operator ==(Object other) =>
      other is PlaylistViewSort &&
      other.key == key &&
      other.descending == descending;

  @override
  int get hashCode => Object.hash(key, descending);
}

/// Copia de [entries] ordenada según [sort]. El empate se resuelve por el orden
/// guardado, para que dos ítems iguales (D-175) no bailen entre repintados.
List<PlaylistEntry> sortedPlaylistEntries(
  List<PlaylistEntry> entries,
  PlaylistViewSort sort,
) {
  final List<(int, PlaylistEntry)> indexed = <(int, PlaylistEntry)>[
    for (final (int, PlaylistEntry) pair in entries.indexed) pair,
  ];
  int byKey(PlaylistEntry a, PlaylistEntry b) => switch (sort.key) {
    PlaylistViewSortKey.custom => 0,
    PlaylistViewSortKey.title => a.row.track.title.toLowerCase().compareTo(
      b.row.track.title.toLowerCase(),
    ),
    PlaylistViewSortKey.album =>
      (a.row.track.album?.title ?? '').toLowerCase().compareTo(
        (b.row.track.album?.title ?? '').toLowerCase(),
      ),
    PlaylistViewSortKey.addedAt => a.addedAt.compareTo(b.addedAt),
    PlaylistViewSortKey.duration => _durationMs(a).compareTo(_durationMs(b)),
  };
  indexed.sort(((int, PlaylistEntry) a, (int, PlaylistEntry) b) {
    final int byColumn = byKey(a.$2, b.$2);
    return byColumn != 0 ? byColumn : a.$1.compareTo(b.$1);
  });
  final List<PlaylistEntry> sorted = <PlaylistEntry>[
    for (final (int, PlaylistEntry) pair in indexed) pair.$2,
  ];
  return sort.descending ? sorted.reversed.toList() : sorted;
}

/// Misma duración que enseña la fila (D-126): la medida gana a la del catálogo.
int _durationMs(PlaylistEntry entry) =>
    entry.row.measuredDurationMs ?? entry.row.track.durationMs;

class PlaylistViewSortController
    extends Notifier<Map<String, PlaylistViewSort>> {
  @override
  Map<String, PlaylistViewSort> build() => const <String, PlaylistViewSort>{};

  PlaylistViewSort of(String playlistId) =>
      state[playlistId] ?? PlaylistViewSort.saved;

  /// Elegir un criterio lo deja ascendente; volver a elegir el activo lo
  /// invierte (clic repetido en la cabecera de escritorio).
  void choose(String playlistId, PlaylistViewSortKey key) {
    final PlaylistViewSort current = of(playlistId);
    _set(
      playlistId,
      PlaylistViewSort(
        key: key,
        descending: key == current.key && !current.descending,
      ),
    );
  }

  /// Selector del móvil: cambia de criterio sin invertir.
  void select(String playlistId, PlaylistViewSortKey key) {
    _set(playlistId, PlaylistViewSort(key: key));
  }

  void reverse(String playlistId) {
    final PlaylistViewSort current = of(playlistId);
    _set(
      playlistId,
      PlaylistViewSort(key: current.key, descending: !current.descending),
    );
  }

  void _set(String playlistId, PlaylistViewSort sort) {
    state = <String, PlaylistViewSort>{...state, playlistId: sort};
  }
}

final NotifierProvider<
  PlaylistViewSortController,
  Map<String, PlaylistViewSort>
>
playlistViewSortProvider =
    NotifierProvider<PlaylistViewSortController, Map<String, PlaylistViewSort>>(
      PlaylistViewSortController.new,
    );
