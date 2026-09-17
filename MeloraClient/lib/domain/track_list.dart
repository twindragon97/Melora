/// Modelos de lista de pistas y su derivación de acciones/privacidad.
/// Dart puro: prohibido importar Flutter en `domain/`.
library;

import 'artwork.dart';
import 'track.dart';
import 'user.dart';

/// Acciones posibles sobre una pista dentro de una lista (`D-11`).
enum TrackAction {
  play,
  playNext,
  addToQueue,
  addToPlaylist,
  like,
  unlike,
  goToAlbum,
  goToArtist,
  download,
  cancelDownload,
  retryDownload,
  choosePick,
  reprioritise,
}

/// Una pista dentro de una lista concreta, con su estado ya resuelto
/// (disponibilidad, reproducción, progreso) y las acciones que el usuario
/// puede tomar sobre ella en este contexto.
class TrackListItem {
  const TrackListItem({
    required this.track,
    required this.artwork,
    required this.availability,
    this.downloadProgress,
    required this.playbackState,
    required this.duration,
    required this.availableActions,
  });

  final Track track;
  final Artwork artwork;
  final Availability availability;
  final DownloadProgress? downloadProgress;
  final PlaybackState playbackState;
  final Duration duration;

  /// Derivadas con [trackActionsFor]. Ninguna pantalla debe recalcularlas
  /// por su cuenta: quien construye el `TrackListItem` llama a esa función
  /// y coloca el resultado aquí.
  final List<TrackAction> availableActions;

  TrackListItem copyWith({
    Track? track,
    Artwork? artwork,
    Availability? availability,
    DownloadProgress? downloadProgress,
    PlaybackState? playbackState,
    Duration? duration,
    List<TrackAction>? availableActions,
  }) {
    return TrackListItem(
      track: track ?? this.track,
      artwork: artwork ?? this.artwork,
      availability: availability ?? this.availability,
      downloadProgress: downloadProgress ?? this.downloadProgress,
      playbackState: playbackState ?? this.playbackState,
      duration: duration ?? this.duration,
      availableActions: availableActions ?? this.availableActions,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is TrackListItem &&
        other.track == track &&
        other.artwork == artwork &&
        other.availability == availability &&
        other.downloadProgress == downloadProgress &&
        other.playbackState == playbackState &&
        other.duration == duration &&
        _listEquals(other.availableActions, availableActions);
  }

  @override
  int get hashCode => Object.hash(
        track,
        artwork,
        availability,
        downloadProgress,
        playbackState,
        duration,
        Object.hashAll(availableActions),
      );

  @override
  String toString() =>
      'TrackListItem(track: ${track.id}, availability: $availability)';
}

/// Tipo de lista de pistas: determina cómo se presenta su cabecera.
enum TrackListKind {
  album,
  artist,
  playlist,
  mix,
  liked,
  history,
  searchResults,
  downloads,
  queue,
}

/// Resumen agregado de disponibilidad de descarga para una [TrackList].
///
/// `cancelled` cuenta solicitudes canceladas por el usuario. [Availability]
/// no tiene un estado "cancelled" propio (una solicitud cancelada
/// simplemente deja de existir y la pista vuelve a proyectarse como
/// `notAvailable`), así que [TrackListDownloadSummary.from] no puede
/// derivarlo a partir de una lista de [TrackListItem]: siempre da 0 ahí.
/// El contador real de cancelaciones lo mantendrá `downloadsController`
/// (fuera de alcance de este bloque) a partir de su propio historial de
/// solicitudes.
class TrackListDownloadSummary {
  const TrackListDownloadSummary({
    required this.total,
    required this.available,
    required this.downloading,
    required this.queued,
    required this.needsPick,
    required this.failed,
    required this.cancelled,
  });

  final int total;
  final int available;
  final int downloading;
  final int queued;
  final int needsPick;
  final int failed;
  final int cancelled;

  /// Agrega los estados de [items]. Ver la nota de la clase sobre por qué
  /// `cancelled` siempre resulta 0 en esta derivación.
  factory TrackListDownloadSummary.from(List<TrackListItem> items) {
    int available = 0;
    int downloading = 0;
    int queued = 0;
    int needsPick = 0;
    int failed = 0;

    for (final TrackListItem item in items) {
      switch (item.availability) {
        case Availability.available:
          available++;
        case Availability.downloading:
          downloading++;
        case Availability.queued:
          queued++;
        case Availability.needsPick:
          needsPick++;
        case Availability.failed:
          failed++;
        case Availability.matching:
        case Availability.notAvailable:
          break;
      }
    }

    return TrackListDownloadSummary(
      total: items.length,
      available: available,
      downloading: downloading,
      queued: queued,
      needsPick: needsPick,
      failed: failed,
      cancelled: 0,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is TrackListDownloadSummary &&
        other.total == total &&
        other.available == available &&
        other.downloading == downloading &&
        other.queued == queued &&
        other.needsPick == needsPick &&
        other.failed == failed &&
        other.cancelled == cancelled;
  }

  @override
  int get hashCode => Object.hash(
        total,
        available,
        downloading,
        queued,
        needsPick,
        failed,
        cancelled,
      );

  @override
  String toString() =>
      'TrackListDownloadSummary(total: $total, available: $available, '
      'downloading: $downloading, queued: $queued, needsPick: $needsPick, '
      'failed: $failed, cancelled: $cancelled)';
}

/// Una lista de pistas: álbum, playlist, mix, resultados de búsqueda...
class TrackList {
  const TrackList({
    required this.id,
    required this.kind,
    required this.title,
    this.subtitle,
    this.artworkId,
    required this.items,
    required this.summary,
  });

  final String id;
  final TrackListKind kind;
  final String title;
  final String? subtitle;
  final String? artworkId;
  final List<TrackListItem> items;
  final TrackListDownloadSummary summary;

  TrackList copyWith({
    String? id,
    TrackListKind? kind,
    String? title,
    String? subtitle,
    String? artworkId,
    List<TrackListItem>? items,
    TrackListDownloadSummary? summary,
  }) {
    return TrackList(
      id: id ?? this.id,
      kind: kind ?? this.kind,
      title: title ?? this.title,
      subtitle: subtitle ?? this.subtitle,
      artworkId: artworkId ?? this.artworkId,
      items: items ?? this.items,
      summary: summary ?? this.summary,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is TrackList &&
        other.id == id &&
        other.kind == kind &&
        other.title == title &&
        other.subtitle == subtitle &&
        other.artworkId == artworkId &&
        _listEquals(other.items, items) &&
        other.summary == summary;
  }

  @override
  int get hashCode => Object.hash(
        id,
        kind,
        title,
        subtitle,
        artworkId,
        Object.hashAll(items),
        summary,
      );

  @override
  String toString() => 'TrackList(id: $id, kind: $kind, title: $title)';
}

/// Deriva las acciones disponibles para [item] según su disponibilidad y
/// los [permissions] del usuario actual. Única función de derivación:
/// ninguna pantalla debe reimplementar estas reglas.
///
/// Reglas (`m0-client-architecture.md` §5 y bloque B1):
/// - `failed` ofrece **solo** `retryDownload` (nunca `choosePick`).
/// - `needsPick` ofrece **solo** `choosePick` (nunca `retryDownload`).
/// - `downloading` ofrece `cancelDownload`.
/// - `queued` ofrece `cancelDownload` y `reprioritise`.
/// - `notAvailable` ofrece `download` solo si el usuario tiene el permiso
///   `downloadsRequest`.
/// - `available` ofrece `play`, `playNext` y `addToQueue`.
/// - `matching` no ofrece ninguna acción propia: es un estado transitorio
///   mientras el servidor resuelve la coincidencia.
/// - `addToPlaylist`, `like`/`unlike`, `goToAlbum` y `goToArtist` están
///   siempre disponibles, sin importar el estado de audio.
List<TrackAction> trackActionsFor(
  TrackListItem item,
  Set<Permission> permissions,
) {
  final List<TrackAction> actions = <TrackAction>[];
  final Availability availability = item.availability;

  if (availability == Availability.available) {
    actions.add(TrackAction.play);
    actions.add(TrackAction.playNext);
    actions.add(TrackAction.addToQueue);
  }

  actions.add(TrackAction.addToPlaylist);
  actions.add(item.track.isLiked ? TrackAction.unlike : TrackAction.like);
  actions.add(TrackAction.goToAlbum);
  actions.add(TrackAction.goToArtist);

  switch (availability) {
    case Availability.failed:
      actions.add(TrackAction.retryDownload);
    case Availability.needsPick:
      actions.add(TrackAction.choosePick);
    case Availability.downloading:
      actions.add(TrackAction.cancelDownload);
    case Availability.queued:
      actions.add(TrackAction.cancelDownload);
      actions.add(TrackAction.reprioritise);
    case Availability.notAvailable:
      if (permissions.contains(Permission.downloadsRequest)) {
        actions.add(TrackAction.download);
      }
    case Availability.matching:
      // `MATCHING` es una fase del pipeline de una solicitud que el usuario ya
      // hizo, así que sigue pudiendo cancelarla (D-35: un Listener cancela sus
      // propias solicitudes). Lo que no ofrece es repriorizar: todavía no está
      // en cola.
      actions.add(TrackAction.cancelDownload);
    case Availability.available:
      break;
  }

  return List.unmodifiable(actions);
}

/// Proyecta el estado **global** de adquisición ([globalState]) al estado
/// que debe ver un usuario concreto, aplicando la privacidad de `D-83` §1:
/// una descarga ajena no expone su progreso ni su cola a quien no la pidió
/// y no puede ver la cola global.
///
/// - `available` y `notAvailable` se proyectan tal cual, siempre.
/// - `matching`, `queued`, `downloading`, `needsPick` y `failed` solo se
///   ven en su estado real si [userIsRequester] o [viewerCanSeeGlobalQueue]
///   son ciertos; en caso contrario se proyectan como `notAvailable`.
Availability projectAvailabilityForUser({
  required Availability globalState,
  required bool userIsRequester,
  required bool viewerCanSeeGlobalQueue,
}) {
  if (globalState == Availability.available ||
      globalState == Availability.notAvailable) {
    return globalState;
  }

  final bool canSeeRealState = userIsRequester || viewerCanSeeGlobalQueue;
  return canSeeRealState ? globalState : Availability.notAvailable;
}

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
