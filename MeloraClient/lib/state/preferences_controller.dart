/// Preferencias personales del usuario: los interruptores de Ajustes y de las
/// subvistas de perfil.
///
/// Son **privadas del usuario**, como todo lo que no es catálogo compartido.
/// Se guardan **en el aparato y por usuario** (D-409); la sincronización por
/// cuenta queda para más adelante. Antes de entrar no hay usuario: la pantalla
/// de inicio usa la copia **del aparato** (clave sin usuario).
///
/// **Qué va en esa copia (D-410): sólo lo que tiene efecto cuando todavía no
/// hay usuario** — tema, idioma y `reducedMotion`, este último porque
/// `ReducedMotionScope` gobierna la app entera desde antes de identificarse y
/// no animar es una necesidad de quien sostiene el aparato, no de una cuenta.
/// `gaplessPlayback` y los dos avisos **no** se copian, así que **no
/// sobreviven a cerrar sesión**. La copia refleja el último cambio hecho en
/// cualquier cuenta, y eso es precisamente lo que D-410 acepta.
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

/// Modo de tema (M30, ADR-0045). No es un interruptor: tiene tres valores, así
/// que no cabe en `Map<Preference, bool>`. Va en la misma copia guardada que
/// los interruptores (una sola clave por usuario, un solo escritor) pero se
/// expone por su propio proveedor, para no cambiar el tipo del mapa que ya
/// consumen los ajustes y sus pruebas.
enum AppThemeMode { dark, light, system }

/// Oscuro: es lo que ve hoy todo el mundo (ADR-0045, decisión 4).
const AppThemeMode defaultThemeMode = AppThemeMode.dark;

/// Idioma forzado por el usuario (M30, ADR-0045). `system` sigue al del
/// aparato (D-408.4) y es lo que ve quien no ha elegido nada.
enum AppLanguage { system, english, spanish }

const AppLanguage defaultLanguage = AppLanguage.system;

/// Los interruptores, el modo de tema y el idioma, en el JSON de una sola clave.
String encodePreferences(
  Map<Preference, bool> preferences, {
  AppThemeMode themeMode = defaultThemeMode,
  AppLanguage language = defaultLanguage,
}) => jsonEncode(<String, Object>{
  for (final MapEntry<Preference, bool> entry in preferences.entries)
    entry.key.name: entry.value,
  _themeModeKey: themeMode.name,
  _languageKey: language.name,
});

const String _themeModeKey = 'themeMode';
const String _languageKey = 'language';

/// Un valor ausente, mal tipado o desconocido vale el de omisión.
AppLanguage decodeLanguage(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return defaultLanguage;
  }
  if (decoded is! Map<String, Object?>) {
    return defaultLanguage;
  }
  final Object? stored = decoded[_languageKey];
  for (final AppLanguage language in AppLanguage.values) {
    if (language.name == stored) {
      return language;
    }
  }
  return defaultLanguage;
}

/// Un valor ausente, mal tipado o desconocido vale el de omisión.
AppThemeMode decodeThemeMode(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return defaultThemeMode;
  }
  if (decoded is! Map<String, Object?>) {
    return defaultThemeMode;
  }
  final Object? stored = decoded[_themeModeKey];
  for (final AppThemeMode mode in AppThemeMode.values) {
    if (mode.name == stored) {
      return mode;
    }
  }
  return defaultThemeMode;
}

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

  /// Cambio de modo hecho mientras la lectura sigue en vuelo; gana sobre lo
  /// leído, igual que [_changedBeforeLoad].
  AppThemeMode? _themeModeChangedBeforeLoad;
  AppLanguage? _languageChangedBeforeLoad;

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
      _themeModeChangedBeforeLoad = null;
      _languageChangedBeforeLoad = null;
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

  void setThemeMode(AppThemeMode mode) {
    ref.read(themeModeProvider.notifier)._set(mode);
    if (!_isLoaded) {
      _themeModeChangedBeforeLoad = mode;
    }
    unawaited(_persist());
  }

  void setLanguage(AppLanguage language) {
    ref.read(languageProvider.notifier)._set(language);
    if (!_isLoaded) {
      _languageChangedBeforeLoad = language;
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
      // Criterio: se mantiene lo que ya se estaba aplicando sin usuario (tema,
      // idioma y movimiento reducido, que vienen de la copia del aparato) y se
      // reinicia lo que solo tiene sentido dentro de una cuenta. Reiniciar lo
      // primero pintaba un fogonazo oscuro (o animaba) al reanudar la sesión,
      // y la primera lectura del almacén seguro tarda varios segundos. Si el
      // usuario nuevo no tiene valor guardado, la lectura de abajo deja los
      // tres en el de omisión.
      state = <Preference, bool>{
        ...defaultPreferences,
        Preference.reducedMotion: state[Preference.reducedMotion] ?? false,
      };
      _changedBeforeLoad.clear();
      _themeModeChangedBeforeLoad = null;
      _languageChangedBeforeLoad = null;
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
      final AppThemeMode storedMode = raw == null
          ? defaultThemeMode
          : decodeThemeMode(raw);
      ref
          .read(themeModeProvider.notifier)
          ._set(_themeModeChangedBeforeLoad ?? storedMode);
      final AppLanguage storedLanguage = raw == null
          ? defaultLanguage
          : decodeLanguage(raw);
      ref
          .read(languageProvider.notifier)
          ._set(_languageChangedBeforeLoad ?? storedLanguage);
      if (_changedBeforeLoad.isNotEmpty ||
          _themeModeChangedBeforeLoad != null ||
          _languageChangedBeforeLoad != null) {
        _changedBeforeLoad.clear();
        _themeModeChangedBeforeLoad = null;
        _languageChangedBeforeLoad = null;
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
    final String json = encodePreferences(
      state,
      themeMode: ref.read(themeModeProvider),
      language: ref.read(languageProvider),
    );
    // En la copia del aparato va lo que tiene efecto cuando todavía no hay
    // usuario (arranque e inicio de sesión): tema, idioma y movimiento
    // reducido, que envuelve toda la app. El resto de interruptores son del
    // usuario, no hacen nada antes de entrar y no deben sobrevivir al cierre
    // de sesión.
    final String deviceJson = encodePreferences(
      <Preference, bool>{
        ...defaultPreferences,
        Preference.reducedMotion: state[Preference.reducedMotion] ?? false,
      },
      themeMode: ref.read(themeModeProvider),
      language: ref.read(languageProvider),
    );
    final PreferencesStore store = ref.read(preferencesStoreProvider);
    return _writeChain = _writeChain.then((_) async {
      for (final String? key in <String?>{userId, null}) {
        try {
          await store.write(key, key == null ? deviceJson : json);
        } on Object catch (error) {
          debugPrint('Preferencias: no se pudieron guardar: ${error.runtimeType}');
        }
      }
    });
  }
}

/// Solo lo escribe [PreferencesController], que es quien lo guarda y lo lee.
class ThemeModeController extends Notifier<AppThemeMode> {
  @override
  AppThemeMode build() => defaultThemeMode;

  void _set(AppThemeMode mode) => state = mode;
}

final NotifierProvider<ThemeModeController, AppThemeMode> themeModeProvider =
    NotifierProvider<ThemeModeController, AppThemeMode>(
      ThemeModeController.new,
    );

/// Solo lo escribe [PreferencesController], igual que el modo de tema.
class LanguageController extends Notifier<AppLanguage> {
  @override
  AppLanguage build() => defaultLanguage;

  void _set(AppLanguage language) => state = language;
}

final NotifierProvider<LanguageController, AppLanguage> languageProvider =
    NotifierProvider<LanguageController, AppLanguage>(LanguageController.new);

final NotifierProvider<PreferencesController, Map<Preference, bool>>
preferencesControllerProvider =
    NotifierProvider<PreferencesController, Map<Preference, bool>>(
      PreferencesController.new,
    );
