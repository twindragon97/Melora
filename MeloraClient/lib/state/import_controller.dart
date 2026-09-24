/// Controlador del flujo de importación de playlists de Spotify (`D-30`,
/// `D-31`), `m0-client-architecture.md` §6, bloque B3b.
///
/// Avanza de fase con un planificador determinista inyectable, mismo
/// patrón que `toast_controller.dart` y `playback_controller.dart`: nunca
/// `DateTime.now()`, y en tests se sustituye por un planificador manual.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/spotify_import.dart';
import '../mock/mock_spotify_import.dart' as mock_spotify_import;

/// Planifica el siguiente paso del flujo (fin de "fetching", cada pista
/// resuelta durante "importing"). En producción es un `Timer`; en tests, un
/// planificador manual.
typedef ImportScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realImportScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<ImportScheduler> importSchedulerProvider =
    Provider<ImportScheduler>((Ref ref) => realImportScheduler);

/// Cadencia simulada del flujo. Los valores no representan nada real (no
/// hay proveedor de verdad en M0): solo hacen visible el progreso.
const Duration importFetchDelay = Duration(milliseconds: 500);
const Duration importTrackResolutionDelay = Duration(milliseconds: 250);

/// URL de demostración que fuerza `SpotifyImportPhase.providerUnavailable`
/// (`D-40`). El owner la necesita para poder probar ese estado de la UI sin
/// depender de que el proveedor real esté caído de verdad. Detección por
/// subcadena (case-insensitive). Es andamiaje propio de la importación de
/// Spotify (fuera del alcance de M2) y se retira en su propio milestone.
const String providerUnavailableDemoUrl =
    'https://open.spotify.com/playlist/PROVIDERDOWN000000000';

bool _isProviderUnavailableDemoUrl(String url) =>
    url.trim().toLowerCase().contains('providerdown');

/// Estado inmutable del flujo de importación.
class SpotifyImportState {
  const SpotifyImportState({
    required this.phase,
    required this.url,
    this.preview,
    required this.downloadMissingTracks,
    this.summary,
    this.errorMessage,
    required this.resolvedCount,
  });

  const SpotifyImportState.initial()
    : phase = SpotifyImportPhase.idle,
      url = '',
      preview = null,
      downloadMissingTracks = true,
      summary = null,
      errorMessage = null,
      resolvedCount = 0;

  final SpotifyImportPhase phase;
  final String url;
  final SpotifyImportPreview? preview;

  /// Activado por defecto (`D-31`).
  final bool downloadMissingTracks;
  final SpotifyImportSummary? summary;
  final String? errorMessage;

  /// Pistas ya resueltas durante `importing`, para pintar el progreso.
  final int resolvedCount;

  /// Copia con reemplazo de los campos que cambian en su sitio dentro de la
  /// misma fase (`phase`, `downloadMissingTracks`, `resolvedCount`). Los
  /// demás (`url`, `preview`, `summary`, `errorMessage`) solo cambian
  /// construyendo un [SpotifyImportState] nuevo directamente en los
  /// métodos de [ImportController], porque son nulos y `copyWith` con `??`
  /// no podría limpiarlos (mismo convenio que `SessionState`).
  SpotifyImportState copyWith({
    SpotifyImportPhase? phase,
    bool? downloadMissingTracks,
    int? resolvedCount,
  }) {
    return SpotifyImportState(
      phase: phase ?? this.phase,
      url: url,
      preview: preview,
      downloadMissingTracks:
          downloadMissingTracks ?? this.downloadMissingTracks,
      summary: summary,
      errorMessage: errorMessage,
      resolvedCount: resolvedCount ?? this.resolvedCount,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is SpotifyImportState &&
        other.phase == phase &&
        other.url == url &&
        other.preview == preview &&
        other.downloadMissingTracks == downloadMissingTracks &&
        other.summary == summary &&
        other.errorMessage == errorMessage &&
        other.resolvedCount == resolvedCount;
  }

  @override
  int get hashCode => Object.hash(
    phase,
    url,
    preview,
    downloadMissingTracks,
    summary,
    errorMessage,
    resolvedCount,
  );

  @override
  String toString() =>
      'SpotifyImportState(phase: $phase, resolvedCount: $resolvedCount)';
}

class ImportController extends Notifier<SpotifyImportState> {
  /// Invalida cualquier paso de planificador todavía pendiente de un flujo
  /// anterior (mismo patrón de generación que `playback_controller.dart`).
  int _generation = 0;

  @override
  SpotifyImportState build() => const SpotifyImportState.initial();

  /// `submitUrl` → `fetching` → `preview` (o `providerUnavailable` para la
  /// URL de demostración de `D-40`).
  void submitUrl(String url) {
    if (!isSpotifyPlaylistUrl(url)) {
      // La pantalla ya avisa antes de llegar aquí; esto solo impide que el
      // flujo arranque con una cadena cualquiera. Cuando exista servidor,
      // será él quien descargue esa URL.
      return;
    }
    _generation++;
    final int myGeneration = _generation;

    if (_isProviderUnavailableDemoUrl(url)) {
      state = SpotifyImportState(
        phase: SpotifyImportPhase.providerUnavailable,
        url: url,
        downloadMissingTracks: state.downloadMissingTracks,
        resolvedCount: 0,
        errorMessage:
            'Spotify import is temporarily unavailable. '
            'Try again later.',
      );
      return;
    }

    state = SpotifyImportState(
      phase: SpotifyImportPhase.fetching,
      url: url,
      downloadMissingTracks: state.downloadMissingTracks,
      resolvedCount: 0,
    );

    final ImportScheduler schedule = ref.read(importSchedulerProvider);
    schedule(importFetchDelay, () => _onFetched(myGeneration, url));
  }

  void _onFetched(int myGeneration, String url) {
    if (myGeneration != _generation) {
      return;
    }
    state = SpotifyImportState(
      phase: SpotifyImportPhase.preview,
      url: url,
      preview: mock_spotify_import.sampleImportPreview.copyWith(sourceUrl: url),
      downloadMissingTracks: state.downloadMissingTracks,
      resolvedCount: 0,
    );
  }

  /// Activa o desactiva "Download missing tracks" (`D-31`: activado por
  /// defecto, pero desmarcable).
  void setDownloadMissingTracks(bool value) {
    state = state.copyWith(downloadMissingTracks: value);
  }

  /// `preview` → `importing` con progreso simulado → `done` con el resumen.
  void confirmImport() {
    final SpotifyImportPreview? preview = state.preview;
    if (state.phase != SpotifyImportPhase.preview || preview == null) {
      return;
    }
    _generation++;
    final int myGeneration = _generation;
    state = state.copyWith(
      phase: SpotifyImportPhase.importing,
      resolvedCount: 0,
    );
    _scheduleImportTick(myGeneration, preview);
  }

  void _scheduleImportTick(int myGeneration, SpotifyImportPreview preview) {
    final ImportScheduler schedule = ref.read(importSchedulerProvider);
    schedule(
      importTrackResolutionDelay,
      () => _onImportTick(myGeneration, preview),
    );
  }

  void _onImportTick(int myGeneration, SpotifyImportPreview preview) {
    if (myGeneration != _generation) {
      return;
    }
    final int nextResolved = state.resolvedCount + 1;
    if (nextResolved >= preview.trackCount) {
      state = SpotifyImportState(
        phase: SpotifyImportPhase.done,
        url: state.url,
        preview: preview,
        downloadMissingTracks: state.downloadMissingTracks,
        summary: _buildSummary(),
        resolvedCount: preview.trackCount,
      );
      return;
    }
    state = state.copyWith(resolvedCount: nextResolved);
    _scheduleImportTick(myGeneration, preview);
  }

  /// El resumen base (`mock_spotify_import.partialImportSummaryWithFailures`)
  /// asume que las pistas que faltan se descargan. Si el usuario desmarcó
  /// "Download missing tracks" (`D-31`), esas pistas se quedan `pending` en
  /// vez de `downloaded`: nunca se finge una descarga que no se pidió.
  SpotifyImportSummary _buildSummary() {
    const SpotifyImportSummary base =
        mock_spotify_import.partialImportSummaryWithFailures;
    if (state.downloadMissingTracks) {
      return base;
    }
    return SpotifyImportSummary(
      found: base.found,
      downloaded: 0,
      alreadyPresent: base.alreadyPresent,
      pending: base.pending + base.downloaded,
      needsPick: base.needsPick,
      failed: base.failed,
    );
  }

  /// Aborta el flujo en curso (desde `fetching`, `preview` o `importing`) y
  /// vuelve a `idle`, invalidando cualquier paso planificado pendiente.
  void cancel() => _resetToIdle();

  /// Limpia un flujo ya terminado (`done` o `providerUnavailable`) para
  /// poder empezar de cero. Mismo resultado que [cancel]: la diferencia es
  /// solo desde qué punto del flujo se llama.
  void reset() => _resetToIdle();

  void _resetToIdle() {
    _generation++;
    state = SpotifyImportState(
      phase: SpotifyImportPhase.idle,
      url: '',
      downloadMissingTracks: state.downloadMissingTracks,
      resolvedCount: 0,
    );
  }
}

final NotifierProvider<ImportController, SpotifyImportState>
importControllerProvider =
    NotifierProvider<ImportController, SpotifyImportState>(
      ImportController.new,
    );
