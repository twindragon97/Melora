/// Vista local del índice Artists (M10 C11, D-18): recientes o A-Z.
///
/// Es sólo presentación: el orden del servidor (lo último seguido, arriba) no
/// se toca, [sortedFollowedArtists] devuelve una copia. La elección se
/// recuerda en el dispositivo, por usuario, en su propio
/// [FollowedArtistsViewStore].
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/library_saves_repository.dart';
import '../data/auth/token_store.dart';
import 'session_controller.dart';

enum FollowedArtistsView {
  /// El orden del servidor: lo último seguido, arriba. Es el de partida.
  recents,
  name,
}

/// Copia de [entries] (en el orden recibido) ordenada según [view]. A-Z se
/// compara sin distinguir mayúsculas y el empate se resuelve por el orden
/// recibido, para que dos artistas iguales no bailen.
List<FollowedArtistEntry> sortedFollowedArtists(
  List<FollowedArtistEntry> entries,
  FollowedArtistsView view,
) {
  final List<(int, FollowedArtistEntry)> indexed = <(int, FollowedArtistEntry)>[
    for (final (int, FollowedArtistEntry) pair in entries.indexed) pair,
  ];
  indexed.sort(((int, FollowedArtistEntry) a, (int, FollowedArtistEntry) b) {
    final int byColumn = switch (view) {
      FollowedArtistsView.recents => 0,
      FollowedArtistsView.name => a.$2.artist.name.toLowerCase().compareTo(
        b.$2.artist.name.toLowerCase(),
      ),
    };
    return byColumn != 0 ? byColumn : a.$1.compareTo(b.$1);
  });
  return <FollowedArtistEntry>[
    for (final (int, FollowedArtistEntry) pair in indexed) pair.$2,
  ];
}

class FollowedArtistsViewController extends Notifier<FollowedArtistsView> {
  int _generation = 0;
  String? _loadedUserId;

  /// Hubo un cambio mientras la lectura seguía en vuelo: se escribe al acabar.
  bool _hasUnsavedChange = false;
  Future<void> _writeChain = Future<void>.value();

  @override
  FollowedArtistsView build() {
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
        state = FollowedArtistsView.recents;
        _hasUnsavedChange = false;
        unawaited(_load());
      }
    });
    if (ref.read(sessionControllerProvider).user != null) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(_load);
    }
    return FollowedArtistsView.recents;
  }

  void select(FollowedArtistsView view) {
    if (ref.read(sessionControllerProvider).user == null) {
      // Sin usuario no hay dónde guardarlo ni a quién pertenece.
      return;
    }
    state = view;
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
          .read(followedArtistsViewStoreProvider)
          .read(userId);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      _loadedUserId = userId;
      if (_hasUnsavedChange) {
        _hasUnsavedChange = false;
        unawaited(_persist());
      } else if (raw != null) {
        state = decodeFollowedArtistsView(raw);
      }
    } on Object catch (error) {
      debugPrint(
        'followed artists view: could not read (${error.runtimeType})',
      );
    }
  }

  Future<void> _persist() {
    final String? userId = _loadedUserId;
    if (userId == null) {
      return Future<void>.value();
    }
    final String json = encodeFollowedArtistsView(state);
    final FollowedArtistsViewStore store = ref.read(
      followedArtistsViewStoreProvider,
    );
    return _writeChain = _writeChain.then((_) async {
      try {
        await store.write(userId, json);
      } on Object catch (error) {
        debugPrint(
          'followed artists view: could not write (${error.runtimeType})',
        );
      }
    });
  }
}

final NotifierProvider<FollowedArtistsViewController, FollowedArtistsView>
followedArtistsViewProvider =
    NotifierProvider<FollowedArtistsViewController, FollowedArtistsView>(
      FollowedArtistsViewController.new,
    );

String encodeFollowedArtistsView(FollowedArtistsView view) =>
    jsonEncode(<String, String>{'view': view.name});

/// Lo corrupto vale el defecto.
FollowedArtistsView decodeFollowedArtistsView(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return FollowedArtistsView.recents;
  }
  if (decoded is! Map<String, dynamic>) {
    return FollowedArtistsView.recents;
  }
  final Map<String, dynamic> map = decoded;
  return FollowedArtistsView.values
          .where((FollowedArtistsView v) => v.name == map['view'])
          .firstOrNull ??
      FollowedArtistsView.recents;
}
