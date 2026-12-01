/// Preferencias personales del usuario: los interruptores de Ajustes y de las
/// subvistas de perfil.
///
/// Son **privadas del usuario**, como todo lo que no es catálogo compartido.
/// Se guardan **en el aparato y por usuario** (D-409); la sincronización por
/// cuenta queda para más adelante. Antes de entrar no hay usuario: la pantalla
/// de inicio usa la copia **del aparato** (clave sin usuario), que se actualiza
/// con el último cambio hecho en cualquier cuenta.
///
/// Solo existen las preferencias que tienen función en v1. Las que el
/// prototipo enseñaba sin función real —copias offline (`D-04`), avisos de
/// lanzamientos (`D-12`), perfil público y compartir escuchas (`D-46`)— no
/// están aquí ni en ninguna otra parte (`m0-client-architecture.md` §9.4).
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/auth/token_store.dart';
import 'session_controller.dart';

enum Preference {
  gaplessPlayback,
  reducedMotion,
  notifyDownloadFinished,
  notifyServerProblems,
}

/// Valores iniciales: los del prototipo para las preferencias que conserva.
const Map<Preference, bool> defaultPreferences = <Preference, bool>{
  Preference.gaplessPlayback: true,
  Preference.reducedMotion: false,
  Preference.notifyDownloadFinished: true,
  Preference.notifyServerProblems: true,
};

String encodePreferences(Map<Preference, bool> preferences) =>
    jsonEncode(<String, bool>{
      for (final MapEntry<Preference, bool> entry in preferences.entries)
        entry.key.name: entry.value,
    });

/// Clave a clave: una ausente o mal tipada vale su valor por omisión sin
/// invalidar las demás, y un contenido ilegible vale todos los de omisión.
Map<Preference, bool> decodePreferences(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return defaultPreferences;
  }
  if (decoded is! Map<String, Object?>) {
    return defaultPreferences;
  }
  return <Preference, bool>{
    for (final Preference preference in Preference.values)
      preference: decoded[preference.name] is bool
          ? decoded[preference.name]! as bool
          : defaultPreferences[preference]!,
  };
}

/// Pinta ya con los valores por omisión y aplica lo guardado cuando llega,
/// **sin bloquear el arranque** (el almacén seguro puede tardar en Android):
/// el primer fotograma es neutro. Es el mismo mecanismo que
/// `PlaylistViewSortController`. Un cambio hecho mientras la lectura sigue en
/// vuelo gana sobre lo leído.
class PreferencesController extends Notifier<Map<Preference, bool>> {
  int _generation = 0;

  /// Usuario cuya copia se leyó con éxito; `null` mientras no hay lectura
  /// válida, que es cuando no se escribe (se sobrescribiría lo guardado con
  /// valores por omisión).
  String? _loadedUserId;
  bool _isLoaded = false;

  /// Dueño del mapa en memoria, para no escribir lo de A en la clave de B.
  String? _stateUserId;
  final Map<Preference, bool> _changedBeforeLoad = <Preference, bool>{};
  Future<void> _writeChain = Future<void>.value();

  @override
  Map<Preference, bool> build() {
    // Invalidar (la sesión lo hace antes de cambiar de usuario) no avisa al
    // listener de abajo: sin esto una lectura en vuelo de A aterrizaría en B.
    ref.onDispose(() {
      _generation++;
      _isLoaded = false;
      _loadedUserId = null;
      _stateUserId = null;
      _changedBeforeLoad.clear();
    });
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        unawaited(_load());
      }
    });
    // No se puede cambiar el estado durante build.
    Future<void>.microtask(_load);
    return defaultPreferences;
  }

  void toggle(Preference preference) {
    final bool next = !state[preference]!;
    state = <Preference, bool>{...state, preference: next};
    if (!_isLoaded) {
      _changedBeforeLoad[preference] = next;
    }
    unawaited(_persist());
  }

  String? get _userId => ref.read(sessionControllerProvider).user?.id;

  Future<void> _load() async {
    final String? userId = _userId;
    final int generation = ++_generation;
    _isLoaded = false;
    _loadedUserId = null;
    if (_stateUserId != userId) {
      state = defaultPreferences;
      _changedBeforeLoad.clear();
    }
    _stateUserId = userId;
    try {
      final String? raw = await ref.read(preferencesStoreProvider).read(userId);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      final Map<Preference, bool> stored = raw == null
          ? defaultPreferences
          : decodePreferences(raw);
      _loadedUserId = userId;
      _isLoaded = true;
      state = <Preference, bool>{...stored, ..._changedBeforeLoad};
      if (_changedBeforeLoad.isNotEmpty) {
        _changedBeforeLoad.clear();
        unawaited(_persist());
      }
    } on Object catch (error) {
      debugPrint('Preferencias: no se pudieron leer: ${error.runtimeType}');
    }
  }

  /// Escribe la copia del usuario y la del aparato. Un fallo no deshace el
  /// cambio en pantalla: el interruptor sigue como lo dejó el usuario y el
  /// fallo solo se registra.
  Future<void> _persist() {
    if (!_isLoaded) {
      return Future<void>.value();
    }
    final String? userId = _loadedUserId;
    final String json = encodePreferences(state);
    final PreferencesStore store = ref.read(preferencesStoreProvider);
    return _writeChain = _writeChain.then((_) async {
      for (final String? key in <String?>{userId, null}) {
        try {
          await store.write(key, json);
        } on Object catch (error) {
          debugPrint('Preferencias: no se pudieron guardar: ${error.runtimeType}');
        }
      }
    });
  }
}

final NotifierProvider<PreferencesController, Map<Preference, bool>>
preferencesControllerProvider =
    NotifierProvider<PreferencesController, Map<Preference, bool>>(
      PreferencesController.new,
    );
