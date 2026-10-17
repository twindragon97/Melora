/// Vista local del índice Albums (M10 C10, D-18): recientes, A-Z o por
/// artista.
///
/// Es sólo presentación: el orden del servidor (lo último guardado, arriba) no
/// se toca, [sortedLibraryAlbums] devuelve una copia. La elección se recuerda en
/// el dispositivo, por usuario, en su propio [SavedAlbumsViewStore].
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'external_library_controller.dart' show LibraryAlbumItem;
import '../data/auth/token_store.dart';
import 'session_controller.dart';

enum SavedAlbumsView {
  /// El orden del servidor: lo último guardado, arriba. Es el de partida.
  recents,
  title,
  artist,
}

/// Copia de [items] (en el orden recibido) ordenada según [view]. Se compara
/// sin distinguir mayúsculas y el empate se resuelve por el orden recibido,
/// para que dos álbumes iguales no bailen. «Por artista» ordena por el nombre
/// del artista principal y, dentro de él, por título.
List<LibraryAlbumItem> sortedLibraryAlbums(
  List<LibraryAlbumItem> items,
  SavedAlbumsView view,
) {
  final List<(int, LibraryAlbumItem)> indexed = <(int, LibraryAlbumItem)>[
    for (final (int, LibraryAlbumItem) pair in items.indexed) pair,
  ];
  int byText(String a, String b) => a.toLowerCase().compareTo(b.toLowerCase());
  // Un álbum externo sin artista va detrás de todos los que lo tienen.
  int byArtistName(String? a, String? b) => switch ((a, b)) {
    (null, null) => 0,
    (null, _) => 1,
    (_, null) => -1,
    (final String first, final String second) => byText(first, second),
  };
  indexed.sort(((int, LibraryAlbumItem) a, (int, LibraryAlbumItem) b) {
    final LibraryAlbumItem first = a.$2;
    final LibraryAlbumItem second = b.$2;
    final int byColumn = switch (view) {
      SavedAlbumsView.recents => 0,
      SavedAlbumsView.title => byText(first.title, second.title),
      SavedAlbumsView.artist => switch (byArtistName(
        first.artistName,
        second.artistName,
      )) {
        0 => byText(first.title, second.title),
        final int byArtist => byArtist,
      },
    };
    return byColumn != 0 ? byColumn : a.$1.compareTo(b.$1);
  });
  return <LibraryAlbumItem>[
    for (final (int, LibraryAlbumItem) pair in indexed) pair.$2,
  ];
}

class SavedAlbumsViewController extends Notifier<SavedAlbumsView> {
  int _generation = 0;
  String? _loadedUserId;

  /// Hubo un cambio mientras la lectura seguía en vuelo: se escribe al acabar.
  bool _hasUnsavedChange = false;
  Future<void> _writeChain = Future<void>.value();

  @override
  SavedAlbumsView build() {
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
        state = SavedAlbumsView.recents;
        _hasUnsavedChange = false;
        unawaited(_load());
      }
    });
    if (ref.read(sessionControllerProvider).user != null) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(_load);
    }
    return SavedAlbumsView.recents;
  }

  void select(SavedAlbumsView view) {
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
          .read(savedAlbumsViewStoreProvider)
          .read(userId);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      _loadedUserId = userId;
      if (_hasUnsavedChange) {
        _hasUnsavedChange = false;
        unawaited(_persist());
      } else if (raw != null) {
        state = decodeSavedAlbumsView(raw);
      }
    } on Object catch (error) {
      debugPrint('saved albums view: could not read (${error.runtimeType})');
    }
  }

  Future<void> _persist() {
    final String? userId = _loadedUserId;
    if (userId == null) {
      return Future<void>.value();
    }
    final String json = encodeSavedAlbumsView(state);
    final SavedAlbumsViewStore store = ref.read(savedAlbumsViewStoreProvider);
    return _writeChain = _writeChain.then((_) async {
      try {
        await store.write(userId, json);
      } on Object catch (error) {
        debugPrint('saved albums view: could not write (${error.runtimeType})');
      }
    });
  }
}

final NotifierProvider<SavedAlbumsViewController, SavedAlbumsView>
savedAlbumsViewProvider =
    NotifierProvider<SavedAlbumsViewController, SavedAlbumsView>(
      SavedAlbumsViewController.new,
    );

String encodeSavedAlbumsView(SavedAlbumsView view) =>
    jsonEncode(<String, String>{'view': view.name});

/// Lo corrupto vale el defecto.
SavedAlbumsView decodeSavedAlbumsView(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return SavedAlbumsView.recents;
  }
  if (decoded is! Map<String, dynamic>) {
    return SavedAlbumsView.recents;
  }
  final Map<String, dynamic> map = decoded;
  return SavedAlbumsView.values
          .where((SavedAlbumsView v) => v.name == map['view'])
          .firstOrNull ??
      SavedAlbumsView.recents;
}
