/// Controlador de la integración con Last.fm: estado del vínculo y
/// disponibilidad de señales de personalización (`m0-client-architecture.md`
/// §6, bloque B3b).
///
/// El punto más importante de este fichero es `D-15`: vincular o
/// desvincular invalida **selectivamente** (`ref.invalidate`) los
/// providers derivados que dependen de Last.fm, para que la UI se refresque
/// sin reiniciar la app. Ese patrón está pensado para reutilizarse con
/// cualquier integración futura que aporte señales de personalización
/// (ver el comentario de [_invalidateDerivedProviders]).
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/lastfm.dart';
import '../domain/mix.dart';
import '../mock/mock_lastfm.dart' as mock_lastfm;
import '../mock/mock_mixes.dart' as mock_mixes;

class LastFmController extends Notifier<LastFmStatus> {
  @override
  LastFmStatus build() => mock_lastfm.lastFmStatusNotLinked;

  void startLinking() {
    state = mock_lastfm.lastFmStatusLinking;
  }

  /// Completa la vinculación con [username]. En M0, una cuenta recién
  /// vinculada empieza directamente con señales suficientes
  /// (`PersonalizationReadiness.ready`): el estado `warming`/`insufficient`
  /// se fuerza aparte con [setReadiness] (o desde el panel `M0 demo
  /// states`) para poder ver esos estados sin esperar un histórico real
  /// que en M0 no existe.
  void completeLinking(String username) {
    state = LastFmStatus(
      linkState: LastFmLinkState.linked,
      username: username,
      readiness: PersonalizationReadiness.ready,
      attributionText: mock_lastfm.lastFmAttributionTextProvisional,
    );
    _invalidateDerivedProviders();
  }

  void failLinking(String message) {
    state = LastFmStatus(
      linkState: LastFmLinkState.authError,
      readiness: PersonalizationReadiness.insufficient,
      errorMessage: message,
    );
    // Un intento fallido no debería dejar mixes o recomendaciones de una
    // vinculación previa colgando: se invalida igual, aunque en la mayoría
    // de los casos ya estaban vacíos.
    _invalidateDerivedProviders();
  }

  /// Desvincula la cuenta (`D-66`): vuelve al estado "Vincular Last.fm" y
  /// limpia los datos y cachés propios de Last.fm (el propio `state` los
  /// contenía; sustituirlo por el estado "no vinculado" ya los descarta).
  void unlink() {
    state = mock_lastfm.lastFmStatusNotLinked;
    _invalidateDerivedProviders();
  }

  /// Fuerza la disponibilidad de señales (`D-49`), típicamente desde el
  /// panel `M0 demo states`.
  void setReadiness(PersonalizationReadiness readiness) {
    state = state.copyWith(readiness: readiness);
    _invalidateDerivedProviders();
  }

  /// Único punto que conoce "quién depende de Last.fm". El patrón es
  /// reutilizable para cualquier integración futura que aporte señales de
  /// personalización: cuando exista una segunda fuente (por ejemplo, un
  /// historial de escucha local más rico), su controlador añadirá su
  /// propio método de invalidación análogo a este, y los providers
  /// derivados seguirán sin conocer de dónde vienen sus señales.
  void _invalidateDerivedProviders() {
    ref.invalidate(personalizedMixesProvider);
    ref.invalidate(recommendationsProvider);
  }
}

final NotifierProvider<LastFmController, LastFmStatus>
lastFmControllerProvider = NotifierProvider<LastFmController, LastFmStatus>(
  LastFmController.new,
);

/// Mixes personalizados derivados de las señales de Last.fm.
///
/// `D-14`: sin Last.fm vinculado no se generan recomendaciones ni mixes con
/// señales locales, así que este provider devuelve una lista vacía en vez
/// de fabricar contenido de relleno. `D-49`: con la cuenta vinculada pero
/// señales insuficientes (`warming`/`insufficient`), tampoco hay mixes
/// todavía.
///
/// Usa `ref.read`, no `ref.watch`, a propósito: como un cálculo real de
/// mixes sería costoso y no reactivo a cada frame, este provider solo se
/// recalcula cuando algo lo invalida explícitamente con `ref.invalidate`
/// (`D-15`), nunca porque `lastFmControllerProvider` haya cambiado de
/// valor por sí solo. Esa es la pieza que hace observable la invalidación
/// selectiva en los tests.
final Provider<List<Mix>> personalizedMixesProvider = Provider<List<Mix>>((
  Ref ref,
) {
  final LastFmStatus status = ref.read(lastFmControllerProvider);
  if (status.linkState != LastFmLinkState.linked ||
      status.readiness != PersonalizationReadiness.ready) {
    return const <Mix>[];
  }
  return List<Mix>.unmodifiable(mock_mixes.systemMixes);
});

/// Ids de pistas recomendadas a partir de las señales de Last.fm.
///
/// Hueco de dominio: no existe un modelo `Recommendation` propio en
/// `domain/`, así que este provider reutiliza el `Mix` de estrategia
/// `discovery` de `mock_mixes.dart` (semánticamente es justo eso: "picks
/// nuevos para ti basados en lo que ya escuchas") en vez de inventar un
/// tipo nuevo para este bloque. Igual que `personalizedMixesProvider`, usa
/// `ref.read` para que solo cambie cuando se invalide explícitamente.
final Provider<List<String>> recommendationsProvider = Provider<List<String>>((
  Ref ref,
) {
  final LastFmStatus status = ref.read(lastFmControllerProvider);
  if (status.linkState != LastFmLinkState.linked ||
      status.readiness != PersonalizationReadiness.ready) {
    return const <String>[];
  }
  return List<String>.unmodifiable(mock_mixes.discoveryMix.trackIds);
});
