/// Textos de los errores de la importación (spec M20 §1.4 y §1.8). Viven
/// aparte de `AppStrings` porque dependen de los códigos del repositorio, y
/// `ui/strings` no importa la capa de datos.
library;

import '../../data/api/library_saves_repository.dart';
import '../../data/api/spotify_imports_repository.dart';
import '../../ui/strings/app_strings.dart';

/// Texto del fallo de la vista previa o del `POST`.
String importRequestErrorMessage(SpotifyImportErrorCode code) {
  return switch (code) {
    SpotifyImportErrorCode.urlUnsupported => AppStrings.spotifyImportUrlInvalid,
    SpotifyImportErrorCode.notFound => AppStrings.spotifyImportNotFoundMessage,
    SpotifyImportErrorCode.unavailable => AppStrings.spotifyImportUnavailable,
    SpotifyImportErrorCode.rateLimited => AppStrings.spotifyImportRateLimited,
    SpotifyImportErrorCode.upstreamTimeout =>
      AppStrings.spotifyImportUpstreamTimeout,
    SpotifyImportErrorCode.tooManyRequests =>
      AppStrings.spotifyImportTooManyRequests,
    SpotifyImportErrorCode.tooManyActive =>
      AppStrings.spotifyImportTooManyActive,
    SpotifyImportErrorCode.dailyLimit => AppStrings.spotifyImportDailyLimit,
    SpotifyImportErrorCode.downloadForbidden =>
      AppStrings.spotifyImportForbidden,
    SpotifyImportErrorCode.playlistLimitReached =>
      AppStrings.spotifyImportPlaylistLimit,
    SpotifyImportErrorCode.albumNotFound =>
      AppStrings.spotifyImportAlbumNotFound,
    SpotifyImportErrorCode.providerRateLimited =>
      AppStrings.spotifyImportProviderRateLimited,
    SpotifyImportErrorCode.providerUnavailable =>
      AppStrings.spotifyImportProviderUnavailable,
    SpotifyImportErrorCode.albumNotImportable => AppStrings.albumNotImportable,
    SpotifyImportErrorCode.albumImportCapReached =>
      AppStrings.albumImportCapReached,
    SpotifyImportErrorCode.network => AppStrings.spotifyImportNetwork,
    SpotifyImportErrorCode.trackNotFound =>
      AppStrings.spotifyImportTrackNotFound,
    SpotifyImportErrorCode.wrongKind ||
    SpotifyImportErrorCode.alreadyImported ||
    SpotifyImportErrorCode.unexpected ||
    SpotifyImportErrorCode.invalidResponse =>
      AppStrings.spotifyImportUnexpected,
  };
}

/// Texto del fallo al guardar la candidata elegida (el `PUT` de álbumes
/// externos, que habla con otros códigos que el `POST` del enlace).
String albumSaveErrorMessage(LibrarySavesErrorCode code) {
  return switch (code) {
    LibrarySavesErrorCode.providerRateLimited =>
      AppStrings.spotifyImportProviderRateLimited,
    LibrarySavesErrorCode.providerUnavailable =>
      AppStrings.spotifyImportProviderUnavailable,
    LibrarySavesErrorCode.importCapReached => AppStrings.albumImportCapReached,
    LibrarySavesErrorCode.notImportable => AppStrings.albumNotImportable,
    LibrarySavesErrorCode.notFound => AppStrings.spotifyImportAlbumNotFound,
    LibrarySavesErrorCode.network => AppStrings.spotifyImportNetwork,
    _ => AppStrings.libraryUpdateFailed,
  };
}

/// Texto de una importación que falló en el servidor (`failure_class`).
String importFailureMessage(SpotifyImportFailure failure) {
  return switch (failure) {
    SpotifyImportFailure.notFound => AppStrings.spotifyImportNotFoundMessage,
    SpotifyImportFailure.unavailable ||
    SpotifyImportFailure.providerChanged => AppStrings.spotifyImportUnavailable,
    SpotifyImportFailure.incomplete => AppStrings.spotifyImportIncomplete,
    SpotifyImportFailure.rateLimited => AppStrings.spotifyImportRateLimited,
    SpotifyImportFailure.upstreamTimeout =>
      AppStrings.spotifyImportUpstreamTimeout,
    SpotifyImportFailure.tooLarge => AppStrings.spotifyImportTooLarge,
    SpotifyImportFailure.interrupted => AppStrings.spotifyImportInterrupted,
  };
}
