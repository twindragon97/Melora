/// Download de un resultado externo (M7 C6): lo que la pantalla sabe de las
/// filas del proveedor que el usuario ha pedido en esta sesión.
///
/// Va por su propio contrato (`POST /me/downloads/search-result`) y **nunca**
/// por `handleTrackAction`: la fila externa rellena `Track` con el `video_id`
/// como id y no tiene `track_id` (hallazgo B5).
///
/// El estado es local: la respuesta del servidor ya dice en qué quedó la
/// descarga (`created`, `joined`...), y la fila lo refleja sin volver a pedir
/// la búsqueda. Al repetir la consulta, el servidor la clasificará como
/// «On your server» (D-149) y este estado deja de hacer falta.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../data/api/external_download_repository.dart';
import '../domain/session.dart';
import '../domain/track.dart';
import '../ui/strings/app_strings.dart';
import 'download_sync_store.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Planifica el sondeo periódico y devuelve cómo pararlo. En producción se
/// apoya en un `Timer`; los tests lo sustituyen para avanzar a mano.
typedef DownloadTickScheduler =
    void Function() Function(Duration interval, void Function() onTick);

void Function() realDownloadTickScheduler(
  Duration interval,
  void Function() onTick,
) {
  final Timer timer = Timer.periodic(interval, (_) => onTick());
  return timer.cancel;
}

final Provider<DownloadTickScheduler> downloadTickSchedulerProvider =
    Provider<DownloadTickScheduler>((Ref ref) => realDownloadTickScheduler);

/// Cada cuánto se pregunta por el estado de una descarga pedida.
const Duration externalDownloadPollInterval = Duration(seconds: 2);

/// Pasado el primer minuto de sondeo se pregunta con calma.
const Duration externalDownloadFastPollWindow = Duration(minutes: 1);
const Duration externalDownloadSlowPollInterval = Duration(seconds: 10);

final int _fastPollPulses =
    externalDownloadFastPollWindow.inSeconds ~/
    externalDownloadPollInterval.inSeconds;

final RegExp _uuidPattern = RegExp(
  r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
);

bool _isTerminalJobState(String state) =>
    state == 'available' || state == 'failed' || state == 'cancelled';

class ExternalDownloadState {
  const ExternalDownloadState({
    this.inFlightVideoIds = const <String>{},
    this.availabilityByVideoId = const <String, Availability>{},
  });

  /// Peticiones que han salido y aún no han vuelto. Un segundo toque sobre
  /// la misma fila no lanza otra.
  final Set<String> inFlightVideoIds;

  /// En qué quedó cada fila tras una respuesta con éxito.
  final Map<String, Availability> availabilityByVideoId;
}

class ExternalDownloadController extends Notifier<ExternalDownloadState> {
  /// Sube en el acto en que el estado se invalida (cierre de sesión). Riverpod
  /// reutiliza este mismo objeto y, si nadie escucha el provider, no lo
  /// reconstruye hasta que alguien lo lea: `ref.mounted` sigue siendo `true`
  /// para una petición de la sesión anterior y leer `state` reconstruiría. Esta
  /// cuenta es lo que la delata, sin leer nada.
  int _generation = 0;

  /// Cómo parar el sondeo de cada fila. Como mucho uno por `video_id`.
  final Map<String, void Function()> _pollCancelers =
      <String, void Function()>{};

  /// El `jobId` que sondea ahora cada fila: el del último `_startPolling`. Un
  /// resultado de otro job (de una petición anterior que aún volaba) se descarta.
  final Map<String, String> _currentJobIds = <String, String>{};

  /// Sondeos con una lectura en vuelo: un pulso no se solapa con el anterior.
  final Set<String> _pollsInFlight = <String>{};

  @override
  ExternalDownloadState build() {
    ref.onDispose(() {
      _generation++;
      for (final void Function() cancel in _pollCancelers.values) {
        cancel();
      }
      _pollCancelers.clear();
      _currentJobIds.clear();
      _pollsInFlight.clear();
    });
    return const ExternalDownloadState();
  }

  /// La respuesta inmediata del 202 es siempre `queued` y sintética: el estado
  /// real de la descarga solo se conoce preguntando por el job.
  void _startPolling(String videoId, String jobId, String baseUrl) {
    // `jobId` viene del servidor y acaba en la URL: si no es un UUID no se
    // sondea y la fila se queda con lo que dijo la respuesta inmediata.
    if (_pollCancelers.containsKey(videoId) || !_uuidPattern.hasMatch(jobId)) {
      return;
    }
    _currentJobIds[videoId] = jobId;
    final int generation = _generation;
    final DownloadTickScheduler schedule = ref.read(
      downloadTickSchedulerProvider,
    );
    int fastPulses = 0;
    void Function() startSlow() => schedule(
      externalDownloadSlowPollInterval,
      () => _poll(videoId, jobId, baseUrl, generation),
    );
    // El planificador es de intervalo fijo: al acabar el primer minuto se
    // cancela y se crea otro más lento. El job puede esperar minutos en
    // `queued` (reintento por límite del proveedor) y no merece 2 s por pulso.
    late void Function() cancelFast;
    cancelFast = schedule(externalDownloadPollInterval, () {
      _poll(videoId, jobId, baseUrl, generation);
      fastPulses++;
      if (fastPulses == _fastPollPulses &&
          _pollCancelers.containsKey(videoId)) {
        cancelFast();
        _pollCancelers[videoId] = startSlow();
      }
    });
    _pollCancelers[videoId] = cancelFast;
  }

  Future<void> _poll(
    String videoId,
    String jobId,
    String baseUrl,
    int generation,
  ) async {
    if (generation != _generation || !_pollsInFlight.add(videoId)) {
      return;
    }
    final ExternalDownloadPollResult result = await ref
        .read(externalDownloadRepositoryProvider)
        .fetchDownload(baseUrl: baseUrl, jobId: jobId);
    if (!ref.mounted || generation != _generation) {
      return;
    }
    _pollsInFlight.remove(videoId);
    // El job ya no es el de esta fila (una petición correcta lo reemplazó
    // mientras este sondeo volaba): su resultado no escribe ni para nada.
    if (_currentJobIds[videoId] != jobId) {
      return;
    }
    switch (result) {
      case ExternalDownloadPollSuccess(:final download):
        state = ExternalDownloadState(
          inFlightVideoIds: state.inFlightVideoIds,
          availabilityByVideoId: <String, Availability>{
            ...state.availabilityByVideoId,
            videoId: availabilityFromJobState(download.state),
          },
        );
        if (_isTerminalJobState(download.state)) {
          _stopPolling(videoId);
        }
        if (download.state == 'available') {
          ref.read(externalDownloadCompletionsProvider.notifier).increment();
        }
      case ExternalDownloadPollGone():
        // El servidor ya no devuelve el job (cancelado desde Descargas, sesión
        // o permiso perdidos): la fila vuelve a «no descargada» y puede
        // pedirse otra vez.
        _stopPolling(videoId);
        state = ExternalDownloadState(
          inFlightVideoIds: state.inFlightVideoIds,
          availabilityByVideoId: <String, Availability>{
            for (final MapEntry<String, Availability> entry
                in state.availabilityByVideoId.entries)
              if (entry.key != videoId) entry.key: entry.value,
          },
        );
      case ExternalDownloadPollRetry():
        break;
    }
  }

  void _stopPolling(String videoId) {
    _pollCancelers.remove(videoId)?.call();
    _currentJobIds.remove(videoId);
  }

  /// Pide la descarga de [videoId]. [title] solo se usa para el aviso.
  /// [retryFailed] sólo lo manda el Try again explícito: pide reencolar un
  /// fallo previo en vez de recibir `previous_failure_skipped`.
  ///
  /// Devuelve `false` sin tocar la red solo si la fila ya tiene una petición
  /// en vuelo. Lo demás no se decide aquí: el botón Download solo existe cuando
  /// la fila pinta `failed` o `not_available`, y el servidor es idempotente
  /// con una descarga viva (M19 R17-S1). El sondeo viejo de la fila se para
  /// solo cuando llega una respuesta correcta, justo antes de arrancar el del
  /// nuevo job (R17-B3); si la petición falla, el viejo sigue.
  Future<bool> request({
    required String videoId,
    required String title,
    bool retryFailed = false,
  }) async {
    if (state.inFlightVideoIds.contains(videoId)) {
      return false;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final int generation = _generation;
    if (baseUrl == null) {
      toast.show(AppStrings.downloadRequestFailed);
      return false;
    }

    state = ExternalDownloadState(
      inFlightVideoIds: <String>{...state.inFlightVideoIds, videoId},
      availabilityByVideoId: state.availabilityByVideoId,
    );
    final ExternalDownloadResult result = await ref
        .read(externalDownloadRepositoryProvider)
        .requestDownload(
          baseUrl: baseUrl,
          videoId: videoId,
          retryFailed: retryFailed,
        );

    // Si la sesión cambió mientras la petición volaba, este estado ya no es
    // de quien la pidió: ni se escribe ni se avisa a quien está ahora.
    if (!ref.mounted || generation != _generation) {
      return true;
    }
    final Set<String> inFlight = <String>{...state.inFlightVideoIds}
      ..remove(videoId);
    switch (result) {
      case ExternalDownloadSuccess(:final response):
        ref
            .read(downloadSyncStoreProvider.notifier)
            .applyActionResponse(
              version: response.version,
              answeredKey: downloadRowKey(
                trackId: null,
                variantKey: null,
                externalVideoId: videoId,
              ),
              rows: true,
            );
        state = ExternalDownloadState(
          inFlightVideoIds: inFlight,
          availabilityByVideoId: <String, Availability>{
            ...state.availabilityByVideoId,
            videoId: response.rowAvailability,
          },
        );
        toast.show(_successMessage(response, title));
        final DownloadInfoResponse? download = response.download;
        // La fila ya está en el servidor y no habrá sondeo que lo avise: se
        // cuenta aquí para que las listas se vuelvan a pedir.
        if (response.result == DownloadResult.alreadyInPool ||
            download?.state == 'available') {
          ref.read(externalDownloadCompletionsProvider.notifier).increment();
        }
        _stopPolling(videoId);
        if (download != null &&
            response.result != DownloadResult.alreadyInPool &&
            !_isTerminalJobState(download.state)) {
          _startPolling(videoId, download.jobId, baseUrl);
        }
      case ExternalDownloadFailure(:final code):
        state = ExternalDownloadState(
          inFlightVideoIds: inFlight,
          availabilityByVideoId: state.availabilityByVideoId,
        );
        toast.show(externalDownloadMessageFor(code));
    }
    return true;
  }
}

String _successMessage(RequestDownloadResponse response, String title) =>
    switch (response.result) {
      // `created` y `joined` ya no los manda esta ruta (auditoría H1); si un
      // servidor antiguo los mandara, se dice lo mismo que con `accepted`.
      DownloadResult.accepted ||
      DownloadResult.created ||
      DownloadResult.joined => AppStrings.downloadStartedFor(title),
      DownloadResult.alreadyInPool => AppStrings.downloadAlreadyOnServer(title),
      DownloadResult.previousFailureSkipped =>
        AppStrings.downloadPreviousFailureSkipped(title),
    };

String externalDownloadMessageFor(ExternalDownloadErrorCode code) =>
    switch (code) {
      ExternalDownloadErrorCode.forbidden => AppStrings.downloadNotAllowed,
      ExternalDownloadErrorCode.validationError =>
        AppStrings.externalDownloadInvalidRequest,
      ExternalDownloadErrorCode.rateLimited =>
        AppStrings.externalDownloadRateLimited,
      ExternalDownloadErrorCode.clickInFlight =>
        AppStrings.externalDownloadClickInFlight,
      ExternalDownloadErrorCode.dailyCapReached =>
        AppStrings.externalDownloadDailyCap,
      ExternalDownloadErrorCode.tooManyActiveRequests =>
        AppStrings.externalDownloadTooManyActive,
      ExternalDownloadErrorCode.videoNotOfficial =>
        AppStrings.externalDownloadNotOfficial,
      ExternalDownloadErrorCode.videoNotAudio =>
        AppStrings.externalDownloadNotAudio,
      ExternalDownloadErrorCode.videoDurationMissing =>
        AppStrings.externalDownloadDurationMissing,
      ExternalDownloadErrorCode.videoDetailsIncomplete =>
        AppStrings.externalDownloadDetailsIncomplete,
      ExternalDownloadErrorCode.providerUnavailable =>
        AppStrings.externalDownloadProviderUnavailable,
      ExternalDownloadErrorCode.unavailable =>
        AppStrings.externalDownloadServerUnavailable,
      ExternalDownloadErrorCode.serverRouteMissing =>
        AppStrings.downloadServerOutdated,
      ExternalDownloadErrorCode.network => AppStrings.downloadRequestFailed,
      ExternalDownloadErrorCode.invalidResponse =>
        AppStrings.externalDownloadUnexpected,
    };

/// Ventana de agrupación: varias descargas terminadas dentro de ella provocan
/// una sola recarga por pantalla, para no gastar el limitador compartido de
/// peticiones del usuario (60/min).
const Duration externalRefreshWindow = Duration(milliseconds: 1500);

/// Programa [onElapsed] tras [delay] y devuelve cómo cancelarlo. Inyectable
/// para que las pruebas no esperen tiempo real.
typedef RefreshDelayScheduler =
    void Function() Function(Duration delay, void Function() onElapsed);

void Function() realRefreshDelayScheduler(
  Duration delay,
  void Function() onElapsed,
) {
  final Timer timer = Timer(delay, onElapsed);
  return timer.cancel;
}

final Provider<RefreshDelayScheduler> externalRefreshDelaySchedulerProvider =
    Provider<RefreshDelayScheduler>((Ref ref) => realRefreshDelayScheduler);

/// Cuenta las tandas de descargas externas terminadas (`available`). Las
/// listas que muestran filas externas la escuchan para volver a pedirse una
/// vez: el servidor ya las clasifica entonces como «On your server» con su
/// pista. El contador sube [externalRefreshWindow] después de la última
/// descarga terminada, no con cada una.
class ExternalDownloadCompletions extends Notifier<int> {
  void Function()? _cancelPending;

  @override
  int build() {
    ref.onDispose(_cancel);
    // Lo pendiente era de quien estaba dentro: al cerrar sesión no se recarga.
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (next.phase != ConnectionPhase.authenticated) {
        _cancel();
      }
    });
    return 0;
  }

  void _cancel() {
    _cancelPending?.call();
    _cancelPending = null;
  }

  /// Anota una descarga terminada y (re)arranca la ventana.
  void increment() {
    _cancel();
    _cancelPending = ref.read(externalRefreshDelaySchedulerProvider)(
      externalRefreshWindow,
      () {
        _cancelPending = null;
        state++;
      },
    );
  }
}

final NotifierProvider<ExternalDownloadCompletions, int>
externalDownloadCompletionsProvider =
    NotifierProvider<ExternalDownloadCompletions, int>(
      ExternalDownloadCompletions.new,
    );

final NotifierProvider<ExternalDownloadController, ExternalDownloadState>
externalDownloadControllerProvider =
    NotifierProvider<ExternalDownloadController, ExternalDownloadState>(
      ExternalDownloadController.new,
    );
