/// Modelos de los tres endpoints de catálogo de M6
/// (`docs/specifications/m6-catalog.md` §4,
/// `MeloraServer/src/melora/interfaces/http/routes/catalog.py`). Parseo
/// tolerante a mano, sin generación de código (ADR-0016 punto 9): cada
/// modelo lee exactamente lo que el servidor manda hoy, campo por campo,
/// incluidos los que M6 siempre deja en `null`/vacío (`artwork`,
/// `download_progress`, `pick_ref`, `failure`, `available_actions`) --
/// omitirlos aquí sería perder parte del contrato sin ningún error que lo
/// señale, justo lo que M6 §6.5 pide evitar.
///
/// **Dos niveles de tolerancia, a propósito.** Los campos que dan
/// identidad y estructura a un objeto (`id`, `title`, `track`,
/// `availability`, `item_id`, `position`...) usan los `_requireX` de más
/// abajo: si faltan o llegan con otro tipo, el `fromJson` lanza
/// `FormatException` en vez de construir un objeto a medias -- el mismo
/// "catch de último recurso" que ya usa `auth_repository.dart` (B1,
/// revisión M2) atrapa esa excepción una capa más arriba, en
/// `catalog_repository.dart`, y la traduce a un resultado de fallo. Los
/// campos que M6 declara "siempre null/vacío hoy" (`artwork`, `pick_ref`,
/// `download_progress`...) usan los `_optionalX`, que devuelven `null` si
/// el valor no está o no es del tipo esperado, sin tirar el objeto entero
/// por una hoja que ni siquiera tiene productor todavía.
library;

import '../../domain/server_artwork.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import 'active_bulk.dart' show ActiveBulk, activeBulkFromListBody;
import 'search_responses.dart' show ExternalArtistOnServer;

/// `track.availability` del recurso compartido (ADR-0011 §8, ADR-0001 §7):
/// **no** es el mismo vocabulario que `track_list_item.availability`
/// (`domain/track.dart Availability`, ADR-0011 §10.2) -- tres valores
/// contra siete, de significado distinto (compartido y sin estado en
/// vuelo, frente a la proyección por usuario). Vive aquí y no en
/// `domain/`, porque ningún modelo de dominio de M0 tiene un campo para la
/// disponibilidad compartida del recurso `track` en sí
/// (`TrackListItem.availability` ya cubre la fila, no el recurso).
enum SharedTrackAvailability {
  metadataOnly,
  available,
  unavailable;

  static SharedTrackAvailability? fromWire(String value) {
    switch (value) {
      case 'metadata_only':
        return SharedTrackAvailability.metadataOnly;
      case 'available':
        return SharedTrackAvailability.available;
      case 'unavailable':
        return SharedTrackAvailability.unavailable;
      default:
        return null;
    }
  }
}

class ArtistSummaryResponse {
  const ArtistSummaryResponse({
    required this.id,
    required this.name,
    this.disambiguation,
  });

  factory ArtistSummaryResponse.fromJson(Map<String, dynamic> json) {
    return ArtistSummaryResponse(
      id: _requireString(json, 'id', 'ArtistSummaryResponse'),
      name: _requireString(json, 'name', 'ArtistSummaryResponse'),
      disambiguation: _optionalString(json['disambiguation']),
    );
  }

  final String id;
  final String name;
  final String? disambiguation;
}

/// Cuerpo `200` de `GET /api/v1/artists`. **Sorpresa frente al resumen de la
/// tarea:** el item de esta lista **no** trae `artwork` -- solo
/// `_artist_detail_body`/`_album_summary_body` lo llevan. Se verificó
/// contra `catalog.py:_artist_summary_body`, que es la única función que
/// construye estos items, y no tiene esa clave.
class ArtistListResponse {
  const ArtistListResponse({required this.items, required this.nextCursor});

  factory ArtistListResponse.fromJson(Map<String, dynamic> json) {
    final List<dynamic> rawItems = _requireList(
      json,
      'items',
      'ArtistListResponse',
    );
    return ArtistListResponse(
      items: rawItems
          .map(
            (Object? item) => ArtistSummaryResponse.fromJson(
              _requireMapValue(item, 'ArtistListResponse.items[]'),
            ),
          )
          .toList(growable: false),
      // Cursor opaco (ADR-0011 §3): se copia tal cual, nunca se interpreta.
      nextCursor: _optionalString(json['next_cursor']),
    );
  }

  final List<ArtistSummaryResponse> items;
  final String? nextCursor;
}

class AlbumSummaryResponse {
  const AlbumSummaryResponse({
    required this.id,
    required this.title,
    required this.releaseDate,
    required this.releaseType,
    required this.edition,
    required this.totalTracks,
    required this.artwork,
  });

  factory AlbumSummaryResponse.fromJson(Map<String, dynamic> json) {
    return AlbumSummaryResponse(
      id: _requireString(json, 'id', 'AlbumSummaryResponse'),
      title: _requireString(json, 'title', 'AlbumSummaryResponse'),
      releaseDate: _optionalDate(json['release_date']),
      releaseType: _requireString(json, 'release_type', 'AlbumSummaryResponse'),
      edition: _requireString(json, 'edition', 'AlbumSummaryResponse'),
      totalTracks: _optionalInt(json['total_tracks']),
      // D-98: sin tabla de carátulas en M6; el campo viaja `null` siempre.
      // Se modela igual para no perder parte del contrato el día que deje
      // de estarlo.
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String id;
  final String title;
  final DateTime? releaseDate;
  final String releaseType;
  final String edition;
  final int? totalTracks;
  final ServerArtwork? artwork;
}

/// Cuerpo `200` de `GET /api/v1/artists/{artist_id}`.
class ArtistDetailResponse {
  const ArtistDetailResponse({
    required this.id,
    required this.name,
    this.disambiguation,
    required this.albums,
    this.canFollowArtist = false,
    this.isFollowed = false,
    this.youtubeMusicBrowseId,
    this.onYourServer,
    this.artwork,
  });

  factory ArtistDetailResponse.fromJson(Map<String, dynamic> json) {
    final List<dynamic> rawAlbums = _requireList(
      json,
      'albums',
      'ArtistDetailResponse',
    );
    // M10 §2.2.5: aditivos y opcionales, como en `AlbumDetailResponse`.
    final Object? rawActions = json['available_actions'];
    final Object? rawUserState = json['user_state'];
    final Object? rawIsFollowed = rawUserState is Map<String, dynamic>
        ? rawUserState['is_followed']
        : null;
    return ArtistDetailResponse(
      id: _requireString(json, 'id', 'ArtistDetailResponse'),
      name: _requireString(json, 'name', 'ArtistDetailResponse'),
      disambiguation: _optionalString(json['disambiguation']),
      albums: rawAlbums
          .map(
            (Object? album) => AlbumSummaryResponse.fromJson(
              _requireMapValue(album, 'ArtistDetailResponse.albums[]'),
            ),
          )
          .toList(growable: false),
      canFollowArtist:
          rawActions is List<dynamic> && rawActions.contains('follow_artist'),
      isFollowed: rawIsFollowed is bool && rawIsFollowed,
      youtubeMusicBrowseId: _nonEmptyString(json['youtube_music_browse_id']),
      onYourServer: ExternalArtistOnServer.tryParse(json['on_your_server']),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String id;
  final String name;
  final String? disambiguation;
  final List<AlbumSummaryResponse> albums;

  /// Carátula del propio artista (M27 S8b); tolerante: ausente o malformada
  /// da `null`, sin ramificar el resto del análisis.
  final ServerArtwork? artwork;

  /// Canal de YouTube Music del artista (M10 v2 B.1), o `null` si aún no se
  /// conoce: sin él no hay página viva a la que ir (D-212).
  final String? youtubeMusicBrowseId;

  /// Pistas y álbumes del artista en el servidor (aditivo, tolerante); la
  /// página de reserva (D-212) pinta las pistas.
  final ExternalArtistOnServer? onYourServer;

  /// El servidor anuncia `follow_artist`: sin la acción, el botón no se pinta.
  final bool canFollowArtist;

  /// `user_state.is_followed` al servir la página.
  final bool isFollowed;
}

class TrackArtistResponse {
  const TrackArtistResponse({
    required this.artistId,
    required this.name,
    required this.role,
    required this.position,
  });

  factory TrackArtistResponse.fromJson(Map<String, dynamic> json) {
    return TrackArtistResponse(
      artistId: _requireString(json, 'artist_id', 'TrackArtistResponse'),
      name: _requireString(json, 'name', 'TrackArtistResponse'),
      role: _requireString(json, 'role', 'TrackArtistResponse'),
      position: _requireInt(json, 'position', 'TrackArtistResponse'),
    );
  }

  final String artistId;
  final String name;

  /// `primary` / `featured` / `remixer` / `performer` (ADR-0001 §2).
  final String role;
  final int position;
}

class TrackAlbumRefResponse {
  const TrackAlbumRefResponse({
    required this.albumId,
    required this.title,
    required this.artwork,
  });

  factory TrackAlbumRefResponse.fromJson(Map<String, dynamic> json) {
    return TrackAlbumRefResponse(
      albumId: _requireString(json, 'album_id', 'TrackAlbumRefResponse'),
      title: _requireString(json, 'title', 'TrackAlbumRefResponse'),
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String albumId;
  final String title;
  final ServerArtwork? artwork;
}

class TrackVariantResponse {
  const TrackVariantResponse({
    required this.versionType,
    required this.explicitness,
    this.versionLabel,
    this.remasterYear,
    required this.isOfficialAudio,
  });

  factory TrackVariantResponse.fromJson(Map<String, dynamic> json) {
    return TrackVariantResponse(
      versionType: _requireString(json, 'version_type', 'TrackVariantResponse'),
      explicitness: _requireString(
        json,
        'explicitness',
        'TrackVariantResponse',
      ),
      versionLabel: _optionalString(json['version_label']),
      remasterYear: _optionalInt(json['remaster_year']),
      isOfficialAudio: _requireBool(
        json,
        'is_official_audio',
        'TrackVariantResponse',
      ),
    );
  }

  final String versionType;

  /// `explicit` / `clean` / `unknown` (ADR-0001 §2).
  final String explicitness;
  final String? versionLabel;
  final int? remasterYear;
  final bool isOfficialAudio;
}

/// El recurso `track` compartido (ADR-0011 §8), idéntico para cualquier
/// usuario que lo pida.
class TrackResponse {
  const TrackResponse({
    required this.id,
    required this.title,
    required this.artists,
    required this.album,
    required this.durationMs,
    required this.isrc,
    required this.variant,
    required this.variantKey,
    required this.availability,
    required this.artwork,
  });

  factory TrackResponse.fromJson(Map<String, dynamic> json) {
    final List<dynamic> rawArtists = _requireList(
      json,
      'artists',
      'TrackResponse',
    );
    final String availabilityWire = _requireString(
      json,
      'availability',
      'TrackResponse',
    );
    return TrackResponse(
      id: _requireString(json, 'id', 'TrackResponse'),
      title: _requireString(json, 'title', 'TrackResponse'),
      artists: rawArtists
          .map(
            (Object? artist) => TrackArtistResponse.fromJson(
              _requireMapValue(artist, 'TrackResponse.artists[]'),
            ),
          )
          .toList(growable: false),
      // `album` ausente o `null` = pista sin álbum (ADR-0020 §1.1). Presente
      // pero que no es un objeto, o sin `album_id`, sigue siendo un error.
      album: json['album'] == null
          ? null
          : TrackAlbumRefResponse.fromJson(
              _requireMap(json, 'album', 'TrackResponse'),
            ),
      durationMs: _requireInt(json, 'duration_ms', 'TrackResponse'),
      // ADR-0001 §5 R1: siempre `null` en v1, sin productor todavía.
      isrc: _optionalString(json['isrc']),
      variant: TrackVariantResponse.fromJson(
        _requireMap(json, 'variant', 'TrackResponse'),
      ),
      variantKey: _requireString(json, 'variant_key', 'TrackResponse'),
      // Un valor que este cliente no reconoce cae a `unavailable`: es el
      // extremo "no hay audio" de este vocabulario de tres valores
      // (ADR-0011 §8). `metadataOnly` también significa "sin audio", pero
      // como estado *normal*; caer ahí para un valor no reconocido
      // afirmaría más de lo que el dato puede sostener sobre si hubo o no
      // un intento, así que se prefiere el extremo más conservador.
      availability:
          SharedTrackAvailability.fromWire(availabilityWire) ??
          SharedTrackAvailability.unavailable,
      artwork: ServerArtwork.tryParse(json['artwork']),
    );
  }

  final String id;
  final String title;
  final List<TrackArtistResponse> artists;
  final TrackAlbumRefResponse? album;
  final int durationMs;
  final String? isrc;
  final TrackVariantResponse variant;
  final String variantKey;
  final SharedTrackAvailability availability;
  final ServerArtwork? artwork;
}

/// `audio: { "asset_id": "..." }` o `audio: null` (ADR-0011 §7.1). El
/// servidor pone este campo **en la fila** (`item['audio']`), no dentro de
/// `track`, así que quien parsea esto es `TrackListItemResponse.fromJson`.
/// Una forma que no encaje -- `audio` ausente, no siendo un objeto, o sin
/// `asset_id` de texto -- se lee igual que `null`: nunca lanza, nunca
/// afirma un asset que el servidor no mandó con esa forma exacta.
String? _assetIdFromAudioField(Object? value) {
  if (value is! Map<String, dynamic>) {
    return null;
  }
  final Object? assetId = value['asset_id'];
  return assetId is String ? assetId : null;
}

/// `audio: { "asset_id": "...", "duration_ms": ... }` (ADR-0011 §7.1 §7.2,
/// D-126): la duración medida del fichero descargado, que no coincide con
/// la del catálogo (`TrackResponse.durationMs`) -- medido, hasta 9 s de
/// diferencia. Mismo criterio de tolerancia que [_assetIdFromAudioField]:
/// una forma que no encaje se lee como "sin duración medida todavía", nunca
/// lanza.
int? _audioDurationMsFromField(Object? value) {
  if (value is! Map<String, dynamic>) {
    return null;
  }
  final Object? durationMs = value['duration_ms'];
  return durationMs is int ? durationMs : null;
}

class UserStateResponse {
  const UserStateResponse({
    required this.isLiked,
    required this.inLibrary,
    this.addedAt,
  });

  factory UserStateResponse.fromJson(Map<String, dynamic> json) {
    return UserStateResponse(
      isLiked: _requireBool(json, 'is_liked', 'UserStateResponse'),
      inLibrary: _requireBool(json, 'in_library', 'UserStateResponse'),
      addedAt: _optionalDate(json['added_at']),
    );
  }

  final bool isLiked;
  final bool inLibrary;
  final DateTime? addedAt;
}

/// `{ failure_class, reason_code }` de ADR-0011 §10.1. Nunca aparece en M6
/// (`failed` no es alcanzable sin descargas, M13), pero se modela igual.
class TrackFailureResponse {
  const TrackFailureResponse({
    required this.failureClass,
    required this.reasonCode,
  });

  factory TrackFailureResponse.fromJson(Map<String, dynamic> json) {
    return TrackFailureResponse(
      failureClass: _requireString(
        json,
        'failure_class',
        'TrackFailureResponse',
      ),
      reasonCode: _requireString(json, 'reason_code', 'TrackFailureResponse'),
    );
  }

  final String failureClass;
  final String reasonCode;
}

/// `download_progress` de ADR-0011 §10.7. Nunca aparece en M6 -- el servidor
/// lo manda siempre `null` hasta M13 --, así que ninguna prueba de este
/// milestone puede recorrer este camino y hay que dejar por escrito lo que
/// tiene de trampa.
///
/// **Dos de los cinco nombres del contrato no coinciden con los del modelo de
/// dominio**, y la versión anterior de esta función leía los del modelo:
/// `percent` en vez de `progress_percent` y `bytes_per_second` en vez de
/// `speed_bytes_per_second`. No fallaba: producía un `DownloadProgress` con
/// esos dos campos a `null`, que según §10.7 es un valor **legítimo** ("stream
/// sin `Content-Length`, progreso indeterminado"). El resultado en M13 habría
/// sido una barra indeterminada y sin velocidad en **todas** las descargas,
/// con aspecto de limitación del proveedor en vez de error de parseo.
DownloadProgress? _downloadProgressFromJson(Object? value) {
  if (value is! Map<String, dynamic>) {
    return null;
  }
  final Object? percent = value['progress_percent'];
  final Object? downloadedBytes = value['downloaded_bytes'];
  final Object? totalBytes = value['total_bytes'];
  final Object? bytesPerSecond = value['speed_bytes_per_second'];
  final Object? etaSeconds = value['eta_seconds'];
  return DownloadProgress(
    // El servidor manda 0-100 (como `percent` de `/me/downloads`); el modelo de
    // dominio, `DownloadBar` y las cadenas trabajan en 0-1.
    percent: percent is num && percent.toDouble().isFinite
        ? percent.toDouble().clamp(0.0, 100.0) / 100
        : null,
    downloadedBytes: downloadedBytes is int ? downloadedBytes : null,
    totalBytes: totalBytes is int ? totalBytes : null,
    bytesPerSecond: bytesPerSecond is num && bytesPerSecond.toDouble().isFinite
        ? bytesPerSecond.toDouble()
        : null,
    etaSeconds: etaSeconds is int ? etaSeconds : null,
  );
}

bool? _upstreamAvailableFromField(Object? upstream) {
  if (upstream is! Map<String, dynamic>) {
    return null;
  }
  final Object? available = upstream['available'];
  return available is bool ? available : null;
}

/// Una fila de `TrackList` (ADR-0011 §10.1), idéntica en forma a la que
/// devolverán playlist, mix, liked songs y búsqueda.
class TrackListItemResponse {
  const TrackListItemResponse({
    required this.itemId,
    required this.position,
    required this.track,
    required this.userState,
    required this.availability,
    required this.playbackState,
    this.downloadProgress,
    this.pickRef,
    this.failure,
    required this.availableActions,
    this.assetId,
    this.measuredDurationMs,
    this.videoId,
    this.acquisitionJob = false,
    this.upstreamAvailable,
  });

  factory TrackListItemResponse.fromJson(Map<String, dynamic> json) {
    final String availabilityWire = _requireString(
      json,
      'availability',
      'TrackListItemResponse',
    );
    final List<dynamic> rawActions = _requireList(
      json,
      'available_actions',
      'TrackListItemResponse',
    );
    final Object? failureJson = json['failure'];
    return TrackListItemResponse(
      itemId: _requireString(json, 'item_id', 'TrackListItemResponse'),
      position: _requireInt(json, 'position', 'TrackListItemResponse'),
      track: TrackResponse.fromJson(
        _requireMap(json, 'track', 'TrackListItemResponse'),
      ),
      userState: UserStateResponse.fromJson(
        _requireMap(json, 'user_state', 'TrackListItemResponse'),
      ),
      // §10.2: un valor que este cliente no reconoce cae a `notAvailable`,
      // nunca a `available` -- mismo razonamiento que
      // `Availability.fromWire` documenta en `domain/track.dart`.
      availability:
          Availability.fromWire(availabilityWire) ?? Availability.notAvailable,
      playbackState: _playbackStateFromWire(
        _requireString(json, 'playback_state', 'TrackListItemResponse'),
      ),
      downloadProgress: _downloadProgressFromJson(json['download_progress']),
      pickRef: _optionalString(json['pick_ref']),
      failure: failureJson is Map<String, dynamic>
          ? TrackFailureResponse.fromJson(failureJson)
          : null,
      // §10.6: acciones que este cliente no reconoce se ignoran, nunca
      // hacen fallar el parseo de la fila entera.
      availableActions: TrackAction.listFromWire(rawActions),
      // ADR-0011 §7.1: la fila lleva `audio: {asset_id}`, no `track`.
      assetId: _assetIdFromAudioField(json['audio']),
      // D-126: la fila también lleva `audio.duration_ms`, no `track`.
      measuredDurationMs: _audioDurationMsFromField(json['audio']),
      // Aditivo (M10 v2 S1b): sólo lo mandan las páginas externas y la
      // consulta de filas; en el resto de pantallas queda `null`.
      videoId: _nonEmptyString(json['video_id']),
      // Aditivo (M14 QF3): un servidor anterior no lo manda, y entonces vale
      // `false` (la fila no se sondea rápido por una cola que no sabemos propia).
      acquisitionJob: json['acquisition_job'] == true,
      // Aditivo (D-258): sólo las filas servidas desde la copia de un álbum
      // externo lo traen, y sólo cuando el proveedor ya no las tiene.
      upstreamAvailable: _upstreamAvailableFromField(json['upstream']),
    );
  }

  /// `upstream.available`, o `null` si la fila no trae `upstream`. `false`
  /// marca la pista como retirada del proveedor.
  final bool? upstreamAvailable;

  final String itemId;
  final int position;

  /// La fila está en curso por un job del propio usuario (un worker la hace o
  /// está a punto de tomarla); `false` si la difirió la cuota o el tope diario.
  final bool acquisitionJob;
  final TrackResponse track;
  final UserStateResponse userState;
  final Availability availability;
  final PlaybackState playbackState;

  /// `video_id` del proveedor con que el servidor casó la pista, o `null`.
  /// Permite seguir la descarga de una fila del catálogo desde una página
  /// externa.
  final String? videoId;
  final DownloadProgress? downloadProgress;
  final String? pickRef;
  final TrackFailureResponse? failure;
  final List<TrackAction> availableActions;

  /// `audio.asset_id` (ADR-0011 §7.1), o `null` si la fila manda `audio:
  /// null` -- "no hay bytes a los que apuntar" (P7, M17).
  final String? assetId;

  /// `audio.duration_ms` (D-126): la duración medida del fichero, o `null`
  /// si la fila manda `audio: null` o no trae ese campo -- una pista sin
  /// descargar no tiene fichero del que medir.
  final int? measuredDurationMs;
}

/// `idle` / `loading` / `playing` / `paused` / `error` (ADR-0011 §10.3):
/// los nombres del wire coinciden letra a letra con `PlaybackState.name`,
/// así que no hace falta una tabla explícita como la de `Availability`.
/// Un valor no reconocido cae a `idle`, el estado inerte.
PlaybackState _playbackStateFromWire(String value) {
  for (final PlaybackState state in PlaybackState.values) {
    if (state.name == value) {
      return state;
    }
  }
  return PlaybackState.idle;
}

/// `track_list` de ADR-0011 §10.1: el descriptor que declara si esta lista
/// admite `Download all`.
class TrackListDescriptorResponse {
  const TrackListDescriptorResponse({
    required this.kind,
    this.id,
    required this.supportsBulkDownload,
    this.revision,
  });

  factory TrackListDescriptorResponse.fromJson(Map<String, dynamic> json) {
    return TrackListDescriptorResponse(
      kind: _requireString(json, 'kind', 'TrackListDescriptorResponse'),
      id: _optionalString(json['id']),
      supportsBulkDownload: _requireBool(
        json,
        'supports_bulk_download',
        'TrackListDescriptorResponse',
      ),
      revision: _optionalInt(json['revision']),
    );
  }

  /// Enumeración abierta por la regla aditiva del ADR-0011 §1: en M6
  /// siempre es `"album"`.
  final String kind;
  final String? id;
  final bool supportsBulkDownload;
  final int? revision;
}

/// `download_summary` de ADR-0011 §10.5.
class DownloadSummaryResponse {
  const DownloadSummaryResponse({
    required this.total,
    required this.available,
    required this.downloading,
    required this.queued,
    required this.needsPick,
    required this.failed,
    required this.cancelled,
  });

  factory DownloadSummaryResponse.fromJson(Map<String, dynamic> json) {
    return DownloadSummaryResponse(
      total: _requireInt(json, 'total', 'DownloadSummaryResponse'),
      available: _requireInt(json, 'available', 'DownloadSummaryResponse'),
      downloading: _requireInt(json, 'downloading', 'DownloadSummaryResponse'),
      queued: _requireInt(json, 'queued', 'DownloadSummaryResponse'),
      needsPick: _requireInt(json, 'needs_pick', 'DownloadSummaryResponse'),
      failed: _requireInt(json, 'failed', 'DownloadSummaryResponse'),
      cancelled: _requireInt(json, 'cancelled', 'DownloadSummaryResponse'),
    );
  }

  /// `null` si falta o está incompleto. [fromJson] exige las siete claves
  /// (Q1 de M14: nunca quitar ninguna); esto es para los sitios donde un
  /// resumen roto no debe invalidar el cuerpo que lo lleva.
  static DownloadSummaryResponse? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    try {
      return DownloadSummaryResponse.fromJson(raw);
    } on FormatException {
      return null;
    }
  }

  final int total;
  final int available;
  final int downloading;
  final int queued;
  final int needsPick;
  final int failed;
  final int cancelled;
}

/// Cuerpo `200` de `GET /api/v1/albums/{album_id}`.
class AlbumDetailResponse {
  const AlbumDetailResponse({
    required this.id,
    required this.title,
    required this.primaryArtistId,
    required this.primaryArtistName,
    required this.releaseDate,
    required this.releaseType,
    required this.edition,
    required this.totalTracks,
    required this.artwork,
    required this.items,
    required this.trackList,
    required this.downloadSummary,
    this.activeBulk,
    this.canSaveAlbum = false,
    this.isSaved = false,
    this.browseId,
  });

  factory AlbumDetailResponse.fromJson(Map<String, dynamic> json) {
    final List<dynamic> rawItems = _requireList(
      json,
      'items',
      'AlbumDetailResponse',
    );
    // M10 §2.2.5: aditivos y opcionales. Un servidor que aún no los emite (o
    // un cuerpo con otra forma) deja el botón oculto, no rompe la página.
    final Object? rawActions = json['available_actions'];
    final Object? rawUserState = json['user_state'];
    final Object? rawIsSaved = rawUserState is Map<String, dynamic>
        ? rawUserState['is_saved']
        : null;
    return AlbumDetailResponse(
      id: _requireString(json, 'id', 'AlbumDetailResponse'),
      title: _requireString(json, 'title', 'AlbumDetailResponse'),
      primaryArtistId: _requireString(
        json,
        'primary_artist_id',
        'AlbumDetailResponse',
      ),
      primaryArtistName: _requireString(
        json,
        'primary_artist_name',
        'AlbumDetailResponse',
      ),
      releaseDate: _optionalDate(json['release_date']),
      releaseType: _requireString(json, 'release_type', 'AlbumDetailResponse'),
      edition: _requireString(json, 'edition', 'AlbumDetailResponse'),
      totalTracks: _optionalInt(json['total_tracks']),
      artwork: ServerArtwork.tryParse(json['artwork']),
      items: rawItems
          .map(
            (Object? item) => TrackListItemResponse.fromJson(
              _requireMapValue(item, 'AlbumDetailResponse.items[]'),
            ),
          )
          .toList(growable: false),
      trackList: TrackListDescriptorResponse.fromJson(
        _requireMap(json, 'track_list', 'AlbumDetailResponse'),
      ),
      downloadSummary: DownloadSummaryResponse.fromJson(
        _requireMap(json, 'download_summary', 'AlbumDetailResponse'),
      ),
      activeBulk: activeBulkFromListBody(json),
      canSaveAlbum:
          rawActions is List<dynamic> && rawActions.contains('save_album'),
      isSaved: rawIsSaved is bool && rawIsSaved,
      browseId: _nonEmptyString(json['browse_id']),
    );
  }

  final String id;
  final String title;
  final String primaryArtistId;

  /// D-261: solo una copia de un álbum guardado de YouTube Music lo trae. Es
  /// aditivo y opcional: no decide ningún tipo, solo a qué página se salta.
  final String? browseId;

  /// `active_bulk` (M14 §4): `null` si no hay lote activo o el servidor aún
  /// no lo emite.
  final ActiveBulk? activeBulk;

  /// El servidor anuncia `save_album`: el solicitante puede guardar y quitar
  /// el álbum. Sin la acción, el botón no se pinta.
  final bool canSaveAlbum;

  /// `user_state.is_saved`: lo que el servidor sabía al servir la página.
  final bool isSaved;

  /// Nombre del artista principal, servido en el cuerpo del álbum.
  ///
  /// El servidor lo une desde `artist` a propósito: deducirlo recorriendo
  /// `items[].track.artists[]` fallaba justo en un álbum sin pistas y dejaba
  /// la cabecera con el nombre en blanco.
  final String primaryArtistName;
  final DateTime? releaseDate;

  /// `album` / `single` / `ep` / `compilation` (M6 §2.1).
  final String releaseType;
  final String edition;
  final int? totalTracks;
  final ServerArtwork? artwork;
  final List<TrackListItemResponse> items;
  final TrackListDescriptorResponse trackList;
  final DownloadSummaryResponse downloadSummary;
}

// --- Helpers de parseo, compartidos por todos los modelos de arriba -------

String _requireString(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is String) {
    return value;
  }
  throw FormatException('$context: falta o no es texto ($field)');
}

int _requireInt(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is int) {
    return value;
  }
  throw FormatException('$context: falta o no es entero ($field)');
}

bool _requireBool(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is bool) {
    return value;
  }
  throw FormatException('$context: falta o no es booleano ($field)');
}

Map<String, dynamic> _requireMap(
  Map<String, dynamic> json,
  String field,
  String context,
) {
  final Object? value = json[field];
  if (value is Map<String, dynamic>) {
    return value;
  }
  throw FormatException('$context: falta o no es un objeto ($field)');
}

List<dynamic> _requireList(
  Map<String, dynamic> json,
  String field,
  String context,
) {
  final Object? value = json[field];
  if (value is List) {
    return value;
  }
  throw FormatException('$context: falta o no es una lista ($field)');
}

Map<String, dynamic> _requireMapValue(Object? value, String context) {
  if (value is Map<String, dynamic>) {
    return value;
  }
  throw FormatException('$context: elemento que no es un objeto');
}

String? _optionalString(Object? value) => value is String ? value : null;

String? _nonEmptyString(Object? value) =>
    value is String && value.isNotEmpty ? value : null;

int? _optionalInt(Object? value) => value is int ? value : null;

/// `DateTime.tryParse` interpreta una fecha sin componente de hora
/// (`release_date`, `"2020-05-15"`, tal como la manda `_format_date` en
/// `catalog.py` vía `date.isoformat()`) como **hora local**, no UTC: en una
/// máquina con huso horario distinto de UTC, dos clientes que parseen el
/// mismo `"2020-05-15"` obtendrían instantes distintos. Para una fecha de
/// calendario eso es ambiguo y evitable, así que una cadena sin `T` se
/// ancla a medianoche UTC antes de parsear. `added_at` (M6: siempre
/// `null`, pero un timestamp completo con hora y zona cuando exista) pasa
/// sin tocar.
DateTime? _optionalDate(Object? value) {
  if (value is! String) {
    return null;
  }
  final String normalized = value.contains('T') ? value : '${value}T00:00:00Z';
  return DateTime.tryParse(normalized);
}
