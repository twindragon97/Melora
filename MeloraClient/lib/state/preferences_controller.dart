/// Preferencias personales del usuario: los interruptores de Ajustes y de las
/// subvistas de perfil.
///
/// Son **privadas del usuario**, como todo lo que no es catálogo compartido.
/// En M0 viven en memoria; con el servidor se persistirán por usuario.
///
/// Solo existen las preferencias que tienen función en v1. Las que el
/// prototipo enseñaba sin función real —copias offline (`D-04`), avisos de
/// lanzamientos (`D-12`), perfil público y compartir escuchas (`D-46`)— no
/// están aquí ni en ninguna otra parte (`m0-client-architecture.md` §9.4).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

enum Preference {
  gaplessPlayback,
  reducedMotion,
  notifyDownloadFinished,
  notifyServerProblems,
  keepListeningHistory,
  useHistoryForRecommendations,
}

/// Valores iniciales: los del prototipo para las preferencias que conserva.
const Map<Preference, bool> defaultPreferences = <Preference, bool>{
  Preference.gaplessPlayback: true,
  Preference.reducedMotion: false,
  Preference.notifyDownloadFinished: true,
  Preference.notifyServerProblems: true,
  Preference.keepListeningHistory: true,
  Preference.useHistoryForRecommendations: true,
};

class PreferencesController extends Notifier<Map<Preference, bool>> {
  @override
  Map<Preference, bool> build() => defaultPreferences;

  void toggle(Preference preference) {
    state = <Preference, bool>{...state, preference: !state[preference]!};
  }
}

final NotifierProvider<PreferencesController, Map<Preference, bool>>
preferencesControllerProvider =
    NotifierProvider<PreferencesController, Map<Preference, bool>>(
      PreferencesController.new,
    );
