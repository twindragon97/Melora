/// Vista local de Liked Songs (M10 C6, D-187): fecha de like, título, artista
/// o álbum, invertible.
///
/// Es sólo presentación, como [PlaylistViewSort]: el orden que manda el
/// servidor (lo último que gustó, arriba) no se toca, [sortedLikedItems]
/// devuelve una copia. La preferencia se recuerda en el dispositivo, por
/// usuario, en su propio [LikedViewSortStore] (no comparte mapa con las
/// playlists: Liked tiene un criterio, el artista, que las playlists no).
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/auth/token_store.dart';
import '../domain/track_list.dart';
import 'session_controller.dart';

enum LikedViewSortKey {
  /// El orden del servidor: lo último que gustó, arriba. Es el de partida.
  dateLiked,
  title,
  artist,
  album,
}

class LikedViewSort {
  const LikedViewSort({
    this.key = LikedViewSortKey.dateLiked,
    this.descending = false,
  });

  final LikedViewSortKey key;

  /// Invertida. Con [LikedViewSortKey.dateLiked] significa «la más antigua
  /// primero».
  final bool descending;

  @override
  bool operator ==(Object other) =>
      other is LikedViewSort &&
      other.key == key &&
      other.descending == descending;

  @override
  int get hashCode => Object.hash(key, descending);
}

/// Copia de [items] (en el orden recibido) ordenada según [sort]. El empate se
/// resuelve por el orden recibido, para que dos pistas iguales no bailen.
List<TrackListItem> sortedLikedItems(
  List<TrackListItem> items,
  LikedViewSort sort,
) {
  String text(TrackListItem item) => switch (sort.key) {
    LikedViewSortKey.dateLiked => '',
    LikedViewSortKey.title => item.track.title,
    LikedViewSortKey.artist => item.track.artistName,
    LikedViewSortKey.album => item.track.albumName ?? '',
  }.toLowerCase();

  final List<(int, TrackListItem)> indexed = <(int, TrackListItem)>[
    for (final (int, TrackListItem) pair in items.indexed) pair,
  ];
  indexed.sort(((int, TrackListItem) a, (int, TrackListItem) b) {
    final int byColumn = text(a.$2).compareTo(text(b.$2));
    return byColumn != 0 ? byColumn : a.$1.compareTo(b.$1);
  });
  final List<TrackListItem> sorted = <TrackListItem>[
    for (final (int, TrackListItem) pair in indexed) pair.$2,
  ];
  return sort.descending ? sorted.reversed.toList() : sorted;
}

class LikedViewSortController extends Notifier<LikedViewSort> {
  int _generation = 0;
  String? _loadedUserId;

  /// Hubo un cambio mientras la lectura seguía en vuelo: se escribe al acabar.
  bool _hasUnsavedChange = false;
  Future<void> _writeChain = Future<void>.value();

  @override
  LikedViewSort build() {
    // Invalidar no crea un `Notifier` nuevo y el listener de abajo no ve el
    // cambio (la sesión invalida antes de cambiar): sin esto `_loadedUserId`
    // seguiría siendo el de A y la elección de B se escribiría en su clave.
    ref.onDispose(() {
      _generation++;
      _loadedUserId = null;
      _hasUnsavedChange = false;
    });
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        state = const LikedViewSort();
        _hasUnsavedChange = false;
        unawaited(_load());
      }
    });
    if (ref.read(sessionControllerProvider).user != null) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(_load);
    }
    return const LikedViewSort();
  }

  /// Elegir un criterio lo deja ascendente (en [LikedViewSortKey.dateLiked],
  /// la más reciente primero); invertir tiene su propio gesto.
  void select(LikedViewSortKey key) => _set(LikedViewSort(key: key));

  void reverse() =>
      _set(LikedViewSort(key: state.key, descending: !state.descending));

  void _set(LikedViewSort sort) {
    if (ref.read(sessionControllerProvider).user == null) {
      // Sin usuario no hay dónde guardarlo ni a quién pertenece.
      return;
    }
    state = sort;
    _hasUnsavedChange = _loadedUserId == null;
    unawaited(_persist());
  }

  /// Carga lo guardado del usuario actual. Lo ya cambiado en memoria gana. Si
  /// la lectura falla no se escribe: se sobrescribiría lo guardado.
  Future<void> _load() async {
    final String? userId = ref.read(sessionControllerProvider).user?.id;
    final int generation = ++_generation;
    _loadedUserId = null;
    if (userId == null) {
      return;
    }
    try {
      final String? raw = await ref
          .read(likedViewSortStoreProvider)
          .read(userId);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      _loadedUserId = userId;
      if (_hasUnsavedChange) {
        _hasUnsavedChange = false;
        unawaited(_persist());
      } else if (raw != null) {
        state = decodeLikedViewSort(raw);
      }
    } on Object catch (error) {
      debugPrint('liked view sort: could not read (${error.runtimeType})');
    }
  }

  Future<void> _persist() {
    final String? userId = _loadedUserId;
    if (userId == null) {
      return Future<void>.value();
    }
    final String json = encodeLikedViewSort(state);
    final LikedViewSortStore store = ref.read(likedViewSortStoreProvider);
    return _writeChain = _writeChain.then((_) async {
      try {
        await store.write(userId, json);
      } on Object catch (error) {
        debugPrint('liked view sort: could not write (${error.runtimeType})');
      }
    });
  }
}

final NotifierProvider<LikedViewSortController, LikedViewSort>
likedViewSortProvider =
    NotifierProvider<LikedViewSortController, LikedViewSort>(
      LikedViewSortController.new,
    );

String encodeLikedViewSort(LikedViewSort sort) => jsonEncode(<String, Object>{
  'key': sort.key.name,
  'reversed': sort.descending,
});

/// Lo corrupto vale el defecto.
LikedViewSort decodeLikedViewSort(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return const LikedViewSort();
  }
  if (decoded is! Map<String, dynamic> || decoded['reversed'] is! bool) {
    return const LikedViewSort();
  }
  final Map<String, dynamic> map = decoded;
  final LikedViewSortKey? key = LikedViewSortKey.values
      .where((LikedViewSortKey k) => k.name == map['key'])
      .firstOrNull;
  return key == null
      ? const LikedViewSort()
      : LikedViewSort(key: key, descending: map['reversed'] as bool);
}
