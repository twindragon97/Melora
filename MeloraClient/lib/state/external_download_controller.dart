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

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../data/api/external_download_repository.dart';
import '../domain/track.dart';
import '../ui/strings/app_strings.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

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

  @override
  ExternalDownloadState build() {
    ref.onDispose(() => _generation++);
    return const ExternalDownloadState();
  }

  /// Pide la descarga de [videoId]. [title] solo se usa para el aviso.
  /// Devuelve `false` sin tocar la red si la fila ya está en vuelo o ya se
  /// pidió con éxito.
  Future<bool> request({required String videoId, required String title}) async {
    if (state.inFlightVideoIds.contains(videoId) ||
        state.availabilityByVideoId.containsKey(videoId)) {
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
        .requestDownload(baseUrl: baseUrl, videoId: videoId);

    // Si la sesión cambió mientras la petición volaba, este estado ya no es
    // de quien la pidió: ni se escribe ni se avisa a quien está ahora.
    if (!ref.mounted || generation != _generation) {
      return true;
    }
    final Set<String> inFlight = <String>{...state.inFlightVideoIds}
      ..remove(videoId);
    switch (result) {
      case ExternalDownloadSuccess(:final response):
        state = ExternalDownloadState(
          inFlightVideoIds: inFlight,
          availabilityByVideoId: <String, Availability>{
            ...state.availabilityByVideoId,
            videoId: response.rowAvailability,
          },
        );
        toast.show(_successMessage(response, title));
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

final NotifierProvider<ExternalDownloadController, ExternalDownloadState>
externalDownloadControllerProvider =
    NotifierProvider<ExternalDownloadController, ExternalDownloadState>(
      ExternalDownloadController.new,
    );
