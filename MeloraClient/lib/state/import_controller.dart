/// Controlador del flujo de importación de una playlist de Spotify (M20 C3,
/// `m20-spotify-import.md` §1.2-§1.4 y §4.2). Habla con el servidor a través de
/// `SpotifyImportsRepository`; ya no hay mock.
///
/// Un solo sondeo activo: se relee `GET /me/spotify-imports/{id}` cada
/// [importPollInterval] con el mismo planificador inyectable de siempre
/// (`toast_controller.dart`, `playback_controller.dart`). El evento
/// `playlist_import.changed` (§1.9) llega en C5; hasta entonces el sondeo es
/// la única fuente de progreso.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/library_saves_repository.dart' show LibrarySavesErrorCode;
import '../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../data/api/response_artworks.dart';
import '../data/api/spotify_imports_repository.dart' as api;
import '../domain/spotify_import.dart';
import '../ui/strings/app_strings.dart';
import 'artwork_store.dart';
import 'import_sync.dart';
import 'library_saves_controller.dart';
import 'saved_albums_controller.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Planifica el siguiente sondeo. En producción es un `Timer`; en tests, un
/// planificador manual (o uno mudo: sin sondeo).
typedef ImportScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realImportScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<ImportScheduler> importSchedulerProvider =
    Provider<ImportScheduler>((Ref ref) => realImportScheduler);

/// El servidor agrega los avisos de progreso como mucho cada 2 s (§1.9): leer
/// más a menudo no enseña nada nuevo.
const Duration importPollInterval = Duration(seconds: 2);

/// Lecturas seguidas fallidas tras las que se deja de sondear y se avisa de
/// que se perdió la conexión. El usuario puede reintentar con un botón.
const int importMaxPollFailures = 5;

/// Estado inmutable del flujo de importación.
class SpotifyImportState {
  const SpotifyImportState({
    required this.phase,
    this.url = '',
    this.preview,
    this.download = true,
    this.job,
    this.activeImportId,
    this.errorCode,
    this.failure,
    this.alreadyImported = const <api.AlreadyImportedPlaylist>[],
    this.trackRow,
    this.pickResolutionId,
    this.isConnectionLost = false,
    this.albumCandidates = const <api.SpotifyAlbumCandidate>[],
    this.albumRef,
    this.savingBrowseId,
    this.albumSaveError,
  });

  const SpotifyImportState.initial() : this(phase: SpotifyImportPhase.idle);

  final SpotifyImportPhase phase;
  final String url;
  final api.SpotifyImportPreview? preview;

  /// «Descargar»: activa por defecto si el usuario puede (D-31, D-282.4).
  final bool download;

  /// Última lectura del trabajo en el servidor.
  final api.SpotifyImport? job;

  /// Id de la importación creada. Sobrevive a «Continue in background»
  /// (D-281.5): es lo que C5 usa para seguirla; sólo se borra al empezar de
  /// cero.
  final String? activeImportId;

  /// Fallo de la vista previa o del `POST`.
  final api.SpotifyImportErrorCode? errorCode;

  /// Fallo de la importación ya creada (`failure_class`).
  final api.SpotifyImportFailure? failure;

  /// Copias existentes de este origen (D-282.3).
  final List<api.AlreadyImportedPlaylist> alreadyImported;

  /// Con [SpotifyImportPhase.trackFound]: la fila que devolvió el servidor.
  final TrackListItemResponse? trackRow;

  /// Con [SpotifyImportPhase.pickTrack]: el expediente de «Needs your pick».
  final String? pickResolutionId;

  /// El sondeo se rindió tras [importMaxPollFailures] fallos seguidos.
  final bool isConnectionLost;

  /// Con [SpotifyImportPhase.chooseAlbum]: las candidatas (§1.6).
  final List<api.SpotifyAlbumCandidate> albumCandidates;

  /// Con [SpotifyImportPhase.albumSaved]: la referencia de `/albums/{ref}`.
  final String? albumRef;

  /// `browse_id` de la candidata que se está guardando; mientras tanto no se
  /// puede tocar otra.
  final String? savingBrowseId;

  /// Fallo de guardar la candidata elegida: la lista se queda para reintentar.
  final LibrarySavesErrorCode? albumSaveError;

  /// Copia que cambia los campos dados. `errorCode`, `failure` y `job` se
  /// limpian con sus `clear…`, porque `??` no puede devolverlos a `null`.
  SpotifyImportState copyWith({
    SpotifyImportPhase? phase,
    api.SpotifyImportPreview? preview,
    bool? download,
    api.SpotifyImport? job,
    String? activeImportId,
    api.SpotifyImportErrorCode? errorCode,
    api.SpotifyImportFailure? failure,
    List<api.AlreadyImportedPlaylist>? alreadyImported,
    bool? isConnectionLost,
    bool clearError = false,
  }) {
    return SpotifyImportState(
      phase: phase ?? this.phase,
      url: url,
      preview: preview ?? this.preview,
      download: download ?? this.download,
      job: job ?? this.job,
      activeImportId: activeImportId ?? this.activeImportId,
      errorCode: clearError ? null : errorCode ?? this.errorCode,
      failure: clearError ? null : failure ?? this.failure,
      alreadyImported: alreadyImported ?? this.alreadyImported,
      trackRow: trackRow,
      pickResolutionId: pickResolutionId,
      isConnectionLost: isConnectionLost ?? this.isConnectionLost,
      albumCandidates: albumCandidates,
      albumRef: albumRef,
      savingBrowseId: savingBrowseId,
      albumSaveError: albumSaveError,
    );
  }

  @override
  String toString() =>
      'SpotifyImportState(phase: $phase, activeImportId: $activeImportId)';
}

class ImportController extends Notifier<SpotifyImportState> {
  /// Invalida lo que sigue en vuelo (vista previa, `POST`, sondeo) cuando el
  /// flujo cambia de rumbo. Mismo patrón que `playback_controller.dart`.
  int _generation = 0;
  int _pollFailures = 0;
  bool _isScreenOpen = false;

  /// La pantalla de progreso está mirando esta importación: el aviso de
  /// «terminada» sobra (m20 §4.2).
  bool get isScreenOpen => _isScreenOpen;

  @override
  SpotifyImportState build() {
    // Riverpod conserva esta instancia al reconstruir (cambio de sesión): lo
    // que sigue en vuelo de la sesión anterior debe quedar descartado.
    _generation++;
    _isScreenOpen = false;
    _pollFailures = 0;
    return const SpotifyImportState.initial();
  }

  String? get _userId => ref.read(sessionControllerProvider).user?.id;

  /// `userId` es el de la sesión al lanzar la llamada: si cambió mientras
  /// esperaba, la respuesta es de otro usuario.
  bool _isCurrent(int generation, String? userId) =>
      ref.mounted && generation == _generation && userId == _userId;

  api.SpotifyImportsRepository get _repository =>
      ref.read(api.spotifyImportsRepositoryProvider);

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  /// Pide la vista previa. Un enlace de álbum o de canción sigue su propio
  /// flujo ([_linkAlbum], [_linkTrack]).
  Future<void> start(String url) async {
    final SpotifyLink? link = parseSpotifyLink(url);
    if (link == null) {
      // La pantalla ya avisa antes de llegar aquí.
      return;
    }
    final int generation = ++_generation;
    _isScreenOpen = true;
    if (link.kind == SpotifyLinkKind.album) {
      await _linkAlbum(url, generation);
      return;
    }
    if (link.kind == SpotifyLinkKind.track) {
      await _linkTrack(url, generation);
      return;
    }
    state = SpotifyImportState(phase: SpotifyImportPhase.fetching, url: url);

    final String? userId = _userId;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      _failRequest(api.SpotifyImportErrorCode.network);
      return;
    }
    final api.SpotifyImportResult<api.SpotifyImportPreview> result =
        await _repository.preview(baseUrl: baseUrl, url: url);
    if (!_isCurrent(generation, userId)) {
      return;
    }
    switch (result) {
      case api.SpotifyImportSuccess(:final value):
        state = SpotifyImportState(
          phase: SpotifyImportPhase.preview,
          url: url,
          preview: value,
          download: value.canDownload,
          alreadyImported: value.alreadyImported,
        );
      case api.SpotifyImportFailureResult(:final code, :final wrongKind):
        if (code == api.SpotifyImportErrorCode.wrongKind) {
          if (wrongKind != 'track') {
            await _linkAlbum(url, generation);
            return;
          }
          await _linkTrack(url, generation);
          return;
        }
        _failRequest(code);
    }
  }

  /// Enlace de álbum (§1.6): el servidor lo busca en YouTube Music y, si está
  /// seguro, lo guarda. [generation] es el de [start].
  Future<void> _linkAlbum(String url, int generation) async {
    state = SpotifyImportState(
      phase: SpotifyImportPhase.findingAlbum,
      url: url,
    );
    final String? userId = _userId;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      _failRequest(api.SpotifyImportErrorCode.network);
      return;
    }
    final api.SpotifyImportResult<api.SpotifyAlbumLinkOutcome> result =
        await _repository.linkAlbum(baseUrl: baseUrl, url: url);
    if (!_isCurrent(generation, userId)) {
      return;
    }
    switch (result) {
      case api.SpotifyImportSuccess(
        value: api.SpotifyAlbumSaved(:final albumRef),
      ):
        _albumSaved(albumRef);
      case api.SpotifyImportSuccess(
        value: api.SpotifyAlbumChoose(:final candidates),
      ):
        if (candidates.isEmpty) {
          _failRequest(api.SpotifyImportErrorCode.albumNotFound);
          return;
        }
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfSpotifyAlbumCandidates(candidates));
        state = SpotifyImportState(
          phase: SpotifyImportPhase.chooseAlbum,
          url: url,
          albumCandidates: candidates,
        );
      case api.SpotifyImportFailureResult(:final code):
        _failRequest(code);
    }
  }

  /// Enlace de canción (§1.7): el servidor la busca y **no descarga** (D-282.2).
  /// `open` deja la fila a la vista; `pick` pide la hoja de versiones.
  Future<void> _linkTrack(String url, int generation) async {
    state = SpotifyImportState(
      phase: SpotifyImportPhase.findingTrack,
      url: url,
    );
    final String? userId = _userId;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      _failRequest(api.SpotifyImportErrorCode.network);
      return;
    }
    final api.SpotifyImportResult<api.SpotifyTrackLinkOutcome> result =
        await _repository.linkTrack(baseUrl: baseUrl, url: url);
    if (!_isCurrent(generation, userId)) {
      return;
    }
    switch (result) {
      case api.SpotifyImportSuccess(value: api.SpotifyTrackOpen(:final row)):
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfTrackRow(row));
        state = SpotifyImportState(
          phase: SpotifyImportPhase.trackFound,
          url: url,
          trackRow: row,
        );
      case api.SpotifyImportSuccess(
        value: api.SpotifyTrackPick(:final resolutionId),
      ):
        state = SpotifyImportState(
          phase: SpotifyImportPhase.pickTrack,
          url: url,
          pickResolutionId: resolutionId,
        );
      case api.SpotifyImportFailureResult(:final code):
        _failRequest(code);
    }
  }

  /// El usuario eligió versión en la hoja: el servidor ya conoce la pista y
  /// el mismo enlace responde `open` sin volver a llamar a Spotify.
  Future<void> openAfterPick() {
    if (state.phase != SpotifyImportPhase.pickTrack) {
      return Future<void>.value();
    }
    return start(state.url);
  }

  /// El usuario eligió una candidata: se guarda por el mismo camino que el
  /// botón de guardar de la página de álbum (`PUT` de D-257). Si falla, la
  /// lista se queda con el error a la vista.
  Future<void> chooseAlbum(api.SpotifyAlbumCandidate candidate) async {
    if (state.phase != SpotifyImportPhase.chooseAlbum ||
        state.savingBrowseId != null) {
      return;
    }
    final int generation = ++_generation;
    final String? userId = _userId;
    // Al instante (R1) y sin el error anterior.
    state = _chooseState(savingBrowseId: candidate.browseId);
    final LibrarySavesErrorCode? failure = await ref
        .read(librarySavesControllerProvider.notifier)
        .saveExternalAlbum(candidate.browseId);
    if (!_isCurrent(generation, userId)) {
      return;
    }
    if (failure != null) {
      state = _chooseState(albumSaveError: failure);
      return;
    }
    // `null` también significa «la escritura se descartó» (cambio de sesión):
    // sólo es éxito si el guardado consta en el estado.
    final bool isSaved = ref
        .read(librarySavesControllerProvider)
        .isSavedExternal(candidate.browseId, rowSaysSaved: false);
    if (!isSaved) {
      state = _chooseState();
      return;
    }
    _albumSaved('ytm:${candidate.browseId}');
  }

  SpotifyImportState _chooseState({
    String? savingBrowseId,
    LibrarySavesErrorCode? albumSaveError,
  }) => SpotifyImportState(
    phase: SpotifyImportPhase.chooseAlbum,
    url: state.url,
    albumCandidates: state.albumCandidates,
    savingBrowseId: savingBrowseId,
    albumSaveError: albumSaveError,
  );

  void _albumSaved(String albumRef) {
    state = SpotifyImportState(
      phase: SpotifyImportPhase.albumSaved,
      url: state.url,
      albumRef: albumRef,
    );
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.spotifyImportAlbumSaved);
    // El álbum recién guardado aún no está en la lista de la Biblioteca.
    unawaited(ref.read(savedAlbumsControllerProvider.notifier).reload());
  }

  /// Activa o desactiva «Download». Sin permiso no hace nada: el servidor lo
  /// rechazaría con 403 (D-282.4).
  void setDownload(bool value) {
    final api.SpotifyImportPreview? preview = state.preview;
    if (preview == null || !preview.canDownload) {
      return;
    }
    state = state.copyWith(download: value);
  }

  /// `preview` → `starting` (al instante) → `importing`. Si el `POST` falla,
  /// vuelve a la vista previa con el error a la vista (R3, R4).
  Future<void> confirm({bool allowDuplicate = false}) async {
    final api.SpotifyImportPreview? preview = state.preview;
    if (state.phase != SpotifyImportPhase.preview || preview == null) {
      return;
    }
    final int generation = ++_generation;
    _isScreenOpen = true;
    state = state.copyWith(
      phase: SpotifyImportPhase.starting,
      clearError: true,
    );

    final String? userId = _userId;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      _backToPreview(api.SpotifyImportErrorCode.network);
      return;
    }
    final api.SpotifyImportResult<api.SpotifyImport> result = await _repository
        .create(
          baseUrl: baseUrl,
          url: state.url,
          download: state.download && preview.canDownload,
          allowDuplicate: allowDuplicate,
        );
    if (!_isCurrent(generation, userId)) {
      return;
    }
    switch (result) {
      case api.SpotifyImportSuccess(:final value):
        _pollFailures = 0;
        _apply(value, generation);
      case api.SpotifyImportFailureResult(:final code, :final alreadyImported):
        _backToPreview(
          code,
          alreadyImported: code == api.SpotifyImportErrorCode.alreadyImported
              ? alreadyImported
              : null,
        );
    }
  }

  /// Vuelve a empezar tras un fallo, desde la vista previa.
  Future<void> retry() => start(state.url);

  /// Un sondeo inmediato tras perder la conexión.
  void refresh() {
    final String? importId = state.activeImportId;
    if (importId == null || state.phase != SpotifyImportPhase.importing) {
      return;
    }
    _pollFailures = 0;
    state = state.copyWith(isConnectionLost: false);
    // Una generación nueva retira la cadena anterior: sólo queda una.
    unawaited(_poll(++_generation));
  }

  /// «Continue in background» (D-281.5): suelta la pantalla y **deja la
  /// importación corriendo en el servidor**. No cancela nada: conserva el id
  /// para que C5 la siga desde la cabecera y Descargas.
  void continueInBackground() {
    final api.SpotifyImport? job = state.job;
    if (job != null && job.state.isActive) {
      // Sin esto, con el canal caído nadie la sigue hasta el próximo `hello`.
      ref.read(importSyncProvider.notifier).track(job);
    }
    _generation++;
    _isScreenOpen = false;
    state = SpotifyImportState(
      phase: SpotifyImportPhase.idle,
      activeImportId: state.activeImportId,
    );
  }

  /// Sale de la pantalla (atrás o cierre): sólo para el sondeo y lo que
  /// siga en vuelo. La importación creada sigue en el servidor.
  void stopWatching() {
    _generation++;
    _isScreenOpen = false;
  }

  /// Abandona lo que aún no se creó (vista previa o lectura) y vuelve al
  /// formulario.
  void cancel() => _reset();

  /// Limpia un flujo terminado para poder empezar de cero.
  void reset() => _reset();

  void _reset() {
    _generation++;
    _isScreenOpen = false;
    state = const SpotifyImportState.initial();
  }

  void _failRequest(api.SpotifyImportErrorCode code) {
    state = SpotifyImportState(
      phase: SpotifyImportPhase.failed,
      url: state.url,
      errorCode: code,
    );
  }

  void _backToPreview(
    api.SpotifyImportErrorCode code, {
    List<api.AlreadyImportedPlaylist>? alreadyImported,
  }) {
    state = state.copyWith(
      phase: SpotifyImportPhase.preview,
      errorCode: code,
      alreadyImported: alreadyImported,
    );
  }

  /// Vuelca una lectura del trabajo al estado y, si sigue activo, planifica
  /// la siguiente.
  void _apply(api.SpotifyImport job, int generation) {
    state = state.copyWith(
      phase: switch (job.state) {
        api.SpotifyImportState.reading ||
        api.SpotifyImportState.resolving ||
        api.SpotifyImportState.unknown => SpotifyImportPhase.importing,
        api.SpotifyImportState.finished => SpotifyImportPhase.done,
        api.SpotifyImportState.failed => SpotifyImportPhase.failed,
      },
      job: job,
      activeImportId: job.id,
      failure: job.failureClass,
      clearError: job.failureClass == null,
    );
    if (job.state.isActive) {
      _schedulePoll(generation);
    }
  }

  void _schedulePoll(int generation) {
    ref.read(importSchedulerProvider)(
      importPollInterval,
      () => unawaited(_poll(generation)),
    );
  }

  Future<void> _poll(int generation) async {
    final String? userId = _userId;
    if (!_isCurrent(generation, userId)) {
      return;
    }
    final String? importId = state.activeImportId;
    final String? baseUrl = _baseUrl;
    if (importId == null || baseUrl == null) {
      return;
    }
    final api.SpotifyImportResult<api.SpotifyImport> result = await _repository
        .get(baseUrl: baseUrl, importId: importId);
    if (!_isCurrent(generation, userId)) {
      return;
    }
    switch (result) {
      case api.SpotifyImportSuccess(:final value):
        _pollFailures = 0;
        _apply(value, generation);
      case api.SpotifyImportFailureResult():
        _pollFailures++;
        if (_pollFailures >= importMaxPollFailures) {
          state = state.copyWith(isConnectionLost: true);
          return;
        }
        _schedulePoll(generation);
    }
  }
}

final NotifierProvider<ImportController, SpotifyImportState>
importControllerProvider =
    NotifierProvider<ImportController, SpotifyImportState>(
      ImportController.new,
    );
