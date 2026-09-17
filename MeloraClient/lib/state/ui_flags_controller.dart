/// Controlador del panel `M0 demo states` (`m0-client-architecture.md` §8).
///
/// **Esto es andamiaje de M0.** Sin backend real no hay otra forma de
/// alcanzar loading/vacío/error/restringido/deshabilitado de forma fiable
/// para el Owner Test Package, así que este controlador permite forzar
/// esos estados desde Ajustes → `M0 demo states`. Se retira, o queda tras
/// un flag de compilación de desarrollo, en cuanto exista backend real
/// (`m0-client-architecture.md` §13.4). Ninguna otra parte de `state/`
/// debe depender de este controlador para su funcionamiento normal.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/lastfm.dart';
import '../domain/session.dart';
import '../domain/user.dart';

/// Estado de carga forzable de una sección de pantalla.
enum SectionLoadState { normal, loading, empty, error }

/// Estado inmutable del panel de demostración.
class UiFlagsState {
  const UiFlagsState({
    this.forcedRole,
    this.forcedLastFmState,
    this.forcedReadiness,
    this.homeState = SectionLoadState.normal,
    this.searchState = SectionLoadState.normal,
    this.libraryState = SectionLoadState.normal,
    this.downloadsState = SectionLoadState.normal,
    this.forcedConnectionPhase,
  });

  final Role? forcedRole;
  final LastFmLinkState? forcedLastFmState;
  final PersonalizationReadiness? forcedReadiness;
  final SectionLoadState homeState;
  final SectionLoadState searchState;
  final SectionLoadState libraryState;
  final SectionLoadState downloadsState;
  final ConnectionPhase? forcedConnectionPhase;

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is UiFlagsState &&
        other.forcedRole == forcedRole &&
        other.forcedLastFmState == forcedLastFmState &&
        other.forcedReadiness == forcedReadiness &&
        other.homeState == homeState &&
        other.searchState == searchState &&
        other.libraryState == libraryState &&
        other.downloadsState == downloadsState &&
        other.forcedConnectionPhase == forcedConnectionPhase;
  }

  @override
  int get hashCode => Object.hash(
        forcedRole,
        forcedLastFmState,
        forcedReadiness,
        homeState,
        searchState,
        libraryState,
        downloadsState,
        forcedConnectionPhase,
      );

  @override
  String toString() => 'UiFlagsState(forcedRole: $forcedRole, '
      'forcedConnectionPhase: $forcedConnectionPhase)';
}

class UiFlagsController extends Notifier<UiFlagsState> {
  @override
  UiFlagsState build() => const UiFlagsState();

  void setForcedRole(Role role) => state = _replace(forcedRole: role);

  void clearForcedRole() => state = _replace(clearRole: true);

  void setForcedLastFmState(LastFmLinkState value) =>
      state = _replace(forcedLastFmState: value);

  void clearForcedLastFmState() => state = _replace(clearLastFmState: true);

  void setForcedReadiness(PersonalizationReadiness value) =>
      state = _replace(forcedReadiness: value);

  void clearForcedReadiness() => state = _replace(clearReadiness: true);

  void setForcedConnectionPhase(ConnectionPhase value) =>
      state = _replace(forcedConnectionPhase: value);

  void clearForcedConnectionPhase() =>
      state = _replace(clearConnectionPhase: true);

  void setHomeState(SectionLoadState value) =>
      state = _replace(homeState: value);

  void setSearchState(SectionLoadState value) =>
      state = _replace(searchState: value);

  void setLibraryState(SectionLoadState value) =>
      state = _replace(libraryState: value);

  void setDownloadsState(SectionLoadState value) =>
      state = _replace(downloadsState: value);

  /// Limpia todos los interruptores de demostración a la vez.
  void resetAll() => state = const UiFlagsState();

  UiFlagsState _replace({
    bool clearRole = false,
    Role? forcedRole,
    bool clearLastFmState = false,
    LastFmLinkState? forcedLastFmState,
    bool clearReadiness = false,
    PersonalizationReadiness? forcedReadiness,
    bool clearConnectionPhase = false,
    ConnectionPhase? forcedConnectionPhase,
    SectionLoadState? homeState,
    SectionLoadState? searchState,
    SectionLoadState? libraryState,
    SectionLoadState? downloadsState,
  }) {
    return UiFlagsState(
      forcedRole: clearRole ? null : (forcedRole ?? state.forcedRole),
      forcedLastFmState: clearLastFmState
          ? null
          : (forcedLastFmState ?? state.forcedLastFmState),
      forcedReadiness: clearReadiness
          ? null
          : (forcedReadiness ?? state.forcedReadiness),
      forcedConnectionPhase: clearConnectionPhase
          ? null
          : (forcedConnectionPhase ?? state.forcedConnectionPhase),
      homeState: homeState ?? state.homeState,
      searchState: searchState ?? state.searchState,
      libraryState: libraryState ?? state.libraryState,
      downloadsState: downloadsState ?? state.downloadsState,
    );
  }
}

final NotifierProvider<UiFlagsController, UiFlagsState>
    uiFlagsControllerProvider =
    NotifierProvider<UiFlagsController, UiFlagsState>(UiFlagsController.new);
