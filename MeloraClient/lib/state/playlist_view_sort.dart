/// Orden de **vista** dentro de una playlist (M9 C10, D-176): por título,
/// álbum, fecha de añadido o duración, invertible.
///
/// Es sólo presentación. Nada de aquí llega al servidor y el orden guardado
/// (el que mueve el editor) no se toca: [sortedPlaylistEntries] devuelve una
/// copia.
///
/// La preferencia es **por playlist** y se recuerda en el dispositivo (C12, D-184):
/// el mapa [PlaylistViewSortController.state] se carga del
/// [PlaylistViewSortStore] del usuario al iniciar sesión y se guarda con cada
/// cambio. Cerrar sesión vacía la memoria (como el resto del estado por
/// usuario) pero no lo guardado: es preferencia suya en este dispositivo.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/auth/token_store.dart';
import 'session_controller.dart';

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
  /// Tope de playlists recordadas por usuario; al pasarlo se olvidan las que
  /// hace más que no se tocan.
  static const int maxRemembered = 500;

  int _generation = 0;
  String? _loadedUserId;

  /// Dueño del mapa que hay en memoria. Si la sesión pasa a otro usuario sin
  /// que se invalide el provider, el mapa del anterior no puede fusionarse con
  /// lo de éste ni escribirse en su clave.
  String? _stateUserId;

  /// Hubo un cambio mientras la carga seguía en vuelo: `_persist` no pudo
  /// escribirlo y se escribe al terminar la carga.
  bool _hasUnsavedChanges = false;
  Future<void> _writeChain = Future<void>.value();

  @override
  Map<String, PlaylistViewSort> build() {
    // Invalidar no crea un `Notifier` nuevo y el listener de abajo no ve el
    // cambio (la sesión invalida antes de cambiar): sin esto `_loadedUserId`
    // seguiría siendo el de A y la elección de B se escribiría en su clave.
    ref.onDispose(() {
      _generation++;
      _loadedUserId = null;
      _stateUserId = null;
      _hasUnsavedChanges = false;
    });
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        unawaited(_load());
      }
    });
    if (ref.read(sessionControllerProvider).user != null) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(_load);
    }
    return const <String, PlaylistViewSort>{};
  }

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
    if (_userId == null) {
      // Sin usuario no hay dónde guardarlo ni a quién pertenece.
      return;
    }
    // Quitar y reinsertar deja la última tocada al final del mapa.
    final Map<String, PlaylistViewSort> next = <String, PlaylistViewSort>{
      ...state,
    }..remove(playlistId);
    next[playlistId] = sort;
    while (next.length > maxRemembered) {
      next.remove(next.keys.first);
    }
    state = next;
    _hasUnsavedChanges = _loadedUserId == null;
    unawaited(_persist());
  }

  String? get _userId => ref.read(sessionControllerProvider).user?.id;

  /// Carga lo guardado del usuario actual. Lo ya cambiado en memoria gana. Si
  /// la lectura falla no se vuelve a escribir: se sobrescribiría lo guardado
  /// con un mapa incompleto.
  Future<void> _load() async {
    final String? userId = _userId;
    final int generation = ++_generation;
    _loadedUserId = null;
    if (_stateUserId != null && _stateUserId != userId) {
      state = const <String, PlaylistViewSort>{};
      _hasUnsavedChanges = false;
    }
    _stateUserId = userId;
    if (userId == null) {
      return;
    }
    try {
      final String? raw = await ref
          .read(playlistViewSortStoreProvider)
          .read(userId);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      final Map<String, PlaylistViewSort> stored = raw == null
          ? const <String, PlaylistViewSort>{}
          : decodePlaylistViewSorts(raw);
      _loadedUserId = userId;
      state = <String, PlaylistViewSort>{...stored, ...state};
      if (_hasUnsavedChanges) {
        _hasUnsavedChanges = false;
        unawaited(_persist());
      }
    } on Object catch (error) {
      debugPrint('playlist view sort: could not read (${error.runtimeType})');
    }
  }

  Future<void> _persist() {
    final String? userId = _loadedUserId;
    if (userId == null) {
      return Future<void>.value();
    }
    final String json = encodePlaylistViewSorts(state);
    final PlaylistViewSortStore store = ref.read(playlistViewSortStoreProvider);
    return _writeChain = _writeChain.then((_) async {
      try {
        await store.write(userId, json);
      } on Object catch (error) {
        debugPrint(
          'playlist view sort: could not write (${error.runtimeType})',
        );
      }
    });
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

String encodePlaylistViewSorts(Map<String, PlaylistViewSort> sorts) =>
    jsonEncode(<String, Object>{
      for (final MapEntry<String, PlaylistViewSort> entry in sorts.entries)
        entry.key: <String, Object>{
          'key': entry.value.key.name,
          'reversed': entry.value.descending,
        },
    });

/// Lee lo guardado. Lo corrupto se ignora y vale el defecto: un JSON ilegible
/// da un mapa vacío, y una entrada mala se salta sin tirar las demás.
Map<String, PlaylistViewSort> decodePlaylistViewSorts(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return const <String, PlaylistViewSort>{};
  }
  if (decoded is! Map<String, dynamic>) {
    return const <String, PlaylistViewSort>{};
  }
  final Map<String, PlaylistViewSort> sorts = <String, PlaylistViewSort>{};
  for (final MapEntry<String, dynamic> entry in decoded.entries) {
    final Object? value = entry.value;
    if (value is! Map<String, dynamic> || value['reversed'] is! bool) {
      continue;
    }
    final PlaylistViewSortKey? key = PlaylistViewSortKey.values
        .where((PlaylistViewSortKey k) => k.name == value['key'])
        .firstOrNull;
    if (key != null) {
      sorts[entry.key] = PlaylistViewSort(
        key: key,
        descending: value['reversed'] as bool,
      );
    }
  }
  while (sorts.length > PlaylistViewSortController.maxRemembered) {
    sorts.remove(sorts.keys.first);
  }
  return sorts;
}
