/// Modelos de lista de pistas y su derivación de acciones/privacidad.
/// Dart puro: prohibido importar Flutter en `domain/`.
library;

import 'artwork.dart';
import 'bulk.dart' show ActiveBulk, BulkSource;
import 'track.dart';
import 'user.dart';
import 'user_state.dart';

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

  /// «Go to radio» (M23c C6). No viene de `available_actions`: la añade
  /// `menuActionsFor` sólo a pistas de catálogo.
  goToRadio,
  download,
  cancelDownload,
  retryDownload,
  choosePick,
  reprioritise;

  /// Traduce un identificador de `available_actions[]` (ADR-0011 §10.6,
  /// `interfaces/http/track_row.py:_ACTIONS_BY_AVAILABILITY`) a la acción de
  /// dominio equivalente, o `null` si el servidor manda algo que este
  /// cliente no reconoce todavía. Sin lanzar (ADR-0011 §1): una acción
  /// nueva del servidor se ignora, no rompe el parseo de la fila.
  ///
  /// Cubre solo las nueve acciones que el contrato define hoy.
  /// `playNext`, `unlike`, `goToAlbum` y `goToArtist` son navegación/estado
  /// que decide el cliente y no tienen wire value todavía -- ninguna fila
  /// de servidor las produce, así que no aparecen en este mapa.
  static TrackAction? fromWire(String value) {
    switch (value) {
      case 'download':
        return TrackAction.download;
      case 'cancel_own_request':
        return TrackAction.cancelDownload;
      case 'reprioritize_own':
        return TrackAction.reprioritise;
      case 'choose_version':
        return TrackAction.choosePick;
      case 'try_again':
        return TrackAction.retryDownload;
      case 'play':
        return TrackAction.play;
      case 'add_to_queue':
        return TrackAction.addToQueue;
      case 'like':
        return TrackAction.like;
      case 'add_to_playlist':
        return TrackAction.addToPlaylist;
      default:
        return null;
    }
  }

  /// Traduce `available_actions[]` entero, ignorando lo que no reconoce
  /// (§10.6: "el cliente... dibuja lo que llega y, si no reconoce una
  /// acción, la ignora"). Mismo patrón que `Permission.setFromWire`.
  static List<TrackAction> listFromWire(Iterable<Object?> values) {
    final List<TrackAction> actions = <TrackAction>[];
    for (final Object? value in values) {
      if (value is! String) {
        continue;
      }
      final TrackAction? action = TrackAction.fromWire(value);
      if (action != null) {
        actions.add(action);
      }
    }
    return List.unmodifiable(actions);
  }
}

/// Una pista dentro de una lista concreta, con su estado ya resuelto
/// (disponibilidad, reproducción, progreso) y las acciones que el usuario
/// puede tomar sobre ella en este contexto.
class TrackListItem {
  const TrackListItem({
    required this.track,
    this.artwork,
    required this.availability,
    this.downloadProgress,
    required this.playbackState,
    required this.duration,
    required this.availableActions,
    this.userState = const TrackUserState(),
    this.acquisitionJob = false,
    this.isUpstreamUnavailable = false,
  });

  /// El servidor marcó la fila como retirada del proveedor (D-258): se pinta
  /// apagada con su etiqueta y no ofrece Download. Si tiene audio, suena.
  final bool isUpstreamUnavailable;

  /// Retirada y sin audio: no hay nada que descargar ni que echar en falta (el
  /// servidor la excluye de "Download all"). Sigue visible en su sitio, pero no
  /// cuenta como pista pendiente ni en el total de la lista.
  bool get isRetired =>
      isUpstreamUnavailable && availability == Availability.notAvailable;

  /// Un job del propio usuario tiene la fila en curso (M14 QF3). Distingue una
  /// `queued` que un worker va a tomar de una diferida por cuota o tope diario.
  final bool acquisitionJob;

  final Track track;

  /// Carátula de la maqueta (C9 la retira). `null` en las filas del servidor:
  /// se pintan con `ArtworkImage.server` por `track.artworkId`.
  final Artwork? artwork;
  final Availability availability;
  final DownloadProgress? downloadProgress;
  final PlaybackState playbackState;

  /// `null` = duración desconocida (D-112); nunca se sustituye por cero.
  final Duration? duration;

  /// De dónde salen depende de quién construye la fila, y desde M13 ya no es
  /// un solo sitio:
  ///
  /// - **Catálogo real**: las manda el servidor en `available_actions[]` y se
  ///   copian tal cual (`server_catalog_controller.dart`,
  ///   `trackListItemFromResponse`). No se derivan aquí, porque el servidor
  ///   recorta a lo que de verdad puede ejecutar hoy (`SERVED_ACTIONS`).
  /// - **Escritura optimista** tras pedir o cancelar: se derivan con
  ///   [trackActionsFor] y **se recortan** a ese mismo conjunto
  ///   (`_servedActionsFor`), para no ofrecer durante unos segundos una
  ///   acción que el servidor retiró a propósito.
  /// - **Catálogo simulado** (M0, `catalog_controller.dart`): [trackActionsFor]
  ///   entera, que es el vocabulario que el prototipo necesita.
  ///
  /// El comentario anterior decía que se derivan siempre con
  /// [trackActionsFor] y que «ninguna pantalla debe recalcularlas». Las dos
  /// mitades dejaron de ser ciertas en M13 y conviene que esto no vuelva a
  /// afirmarlo.
  final List<TrackAction> availableActions;

  /// Lo privado del usuario sobre esta pista (like), mapeado de `user_state`
  /// de la fila; no forma parte del objeto de catálogo [track].
  final TrackUserState userState;

  /// La fila ofrece dar o quitar like. Se obedece a `available_actions`, no se
  /// calcula: el servidor sólo manda `like` (no hay `unlike` en el cable) y el
  /// catálogo simulado deriva uno u otro de `userState`.
  bool get offersLike =>
      availableActions.contains(TrackAction.like) ||
      availableActions.contains(TrackAction.unlike);

  /// [availableActions] con la acción de like que corresponde a [isLiked]
  /// (`unlike` si ya le gusta, `like` si no), en el mismo lugar. Sin like en
  /// la fila, la lista queda tal cual.
  List<TrackAction> actionsForLikeState({required bool isLiked}) {
    final TrackAction likeAction = isLiked
        ? TrackAction.unlike
        : TrackAction.like;
    return <TrackAction>[
      for (final TrackAction action in availableActions)
        action == TrackAction.like || action == TrackAction.unlike
            ? likeAction
            : action,
    ];
  }

  TrackListItem copyWith({
    Track? track,
    Artwork? artwork,
    Availability? availability,
    DownloadProgress? downloadProgress,
    PlaybackState? playbackState,
    Duration? duration,
    List<TrackAction>? availableActions,
    TrackUserState? userState,
    bool? acquisitionJob,
  }) {
    return TrackListItem(
      isUpstreamUnavailable: isUpstreamUnavailable,
      acquisitionJob: acquisitionJob ?? this.acquisitionJob,
      track: track ?? this.track,
      artwork: artwork ?? this.artwork,
      availability: availability ?? this.availability,
      downloadProgress: downloadProgress ?? this.downloadProgress,
      playbackState: playbackState ?? this.playbackState,
      duration: duration ?? this.duration,
      availableActions: availableActions ?? this.availableActions,
      userState: userState ?? this.userState,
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
        other.userState == userState &&
        other.acquisitionJob == acquisitionJob &&
        other.isUpstreamUnavailable == isUpstreamUnavailable &&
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
    userState,
    acquisitionJob,
    isUpstreamUnavailable,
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
    this.matching = 0,
  });

  final int total;
  final int available;
  final int downloading;
  final int queued;
  final int needsPick;
  final int failed;
  final int cancelled;

  /// Pistas con una solicitud en «Matching…». El servidor no manda este
  /// contador en `download_summary`; por defecto es 0 y se deriva de las filas.
  final int matching;

  /// Agrega los estados de [items]. Ver la nota de la clase sobre por qué
  /// `cancelled` siempre resulta 0 en esta derivación.
  factory TrackListDownloadSummary.from(List<TrackListItem> items) {
    int available = 0;
    int downloading = 0;
    int queued = 0;
    int needsPick = 0;
    int failed = 0;
    int matching = 0;

    int total = 0;

    for (final TrackListItem item in items) {
      if (item.isRetired) {
        continue;
      }
      total++;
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
          matching++;
        case Availability.notAvailable:
          break;
      }
    }

    return TrackListDownloadSummary(
      total: total,
      available: available,
      downloading: downloading,
      queued: queued,
      needsPick: needsPick,
      failed: failed,
      cancelled: 0,
      matching: matching,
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
        other.cancelled == cancelled &&
        other.matching == matching;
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
    matching,
  );

  @override
  String toString() =>
      'TrackListDownloadSummary(total: $total, available: $available, '
      'downloading: $downloading, queued: $queued, needsPick: $needsPick, '
      'failed: $failed, cancelled: $cancelled, matching: $matching)';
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
    this.supportsBulkDownload = true,
    this.bulkSource,
    this.activeBulk,
  });

  final String id;
  final TrackListKind kind;
  final String title;
  final String? subtitle;
  final String? artworkId;
  final List<TrackListItem> items;
  final TrackListDownloadSummary summary;

  /// `track_list.supports_bulk_download` (ADR-0011 §10.1). El mock nunca lo
  /// tuvo: por defecto es `true`, que es el comportamiento de siempre --
  /// "Download all" se deshabilita solo cuando quien construye la lista dice
  /// explícitamente que el servidor no lo sirve todavía (M6 §6.3, álbum del
  /// catálogo real: siempre `false` hasta M14).
  final bool supportsBulkDownload;

  /// Lista que "Download all" pide al servidor (M14 C4a): `null` en las que no
  /// tienen lote (mock, artista, género). Sin fuente el botón no puede actuar.
  final BulkSource? bulkSource;

  /// `active_bulk` de la lista: mientras está activo, el botón es "Cancel
  /// download" y la pantalla sondea aunque ninguna fila esté viva todavía.
  final ActiveBulk? activeBulk;

  bool get hasActiveBulk => activeBulk?.state.isActive ?? false;

  /// El lote que una pista en cola de esta lista puede rotar (M15 C2): solo
  /// si sigue activo.
  String? get activeBulkId => hasActiveBulk ? activeBulk!.id : null;

  TrackList copyWith({
    String? id,
    TrackListKind? kind,
    String? title,
    String? subtitle,
    String? artworkId,
    List<TrackListItem>? items,
    TrackListDownloadSummary? summary,
    bool? supportsBulkDownload,
    BulkSource? bulkSource,
    ActiveBulk? activeBulk,
    bool clearActiveBulk = false,
  }) {
    return TrackList(
      id: id ?? this.id,
      kind: kind ?? this.kind,
      title: title ?? this.title,
      subtitle: subtitle ?? this.subtitle,
      artworkId: artworkId ?? this.artworkId,
      items: items ?? this.items,
      summary: summary ?? this.summary,
      supportsBulkDownload: supportsBulkDownload ?? this.supportsBulkDownload,
      bulkSource: bulkSource ?? this.bulkSource,
      activeBulk: clearActiveBulk ? null : activeBulk ?? this.activeBulk,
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
        other.summary == summary &&
        other.supportsBulkDownload == supportsBulkDownload &&
        other.bulkSource?.kind == bulkSource?.kind &&
        other.bulkSource?.id == bulkSource?.id &&
        other.activeBulk?.id == activeBulk?.id &&
        other.activeBulk?.state == activeBulk?.state;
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
    supportsBulkDownload,
    bulkSource?.kind,
    bulkSource?.id,
    activeBulk?.id,
    activeBulk?.state,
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
///   siempre disponibles, sin importar el estado de audio -- salvo
///   `goToAlbum`, que solo se ofrece si la pista tiene álbum (ADR-0020 §1.1).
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
  actions.add(item.userState.isLiked ? TrackAction.unlike : TrackAction.like);
  if (item.track.albumId != null) {
    actions.add(TrackAction.goToAlbum);
  }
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
/// Hay alguna fila todavía en curso de adquisición (`matching`, `queued` o
/// `downloading`). Es la regla de arranque/parada del sondeo de ADR-0009
/// §1: mientras sea cierto, la pantalla que depende de descargas tiene que
/// seguir sondeando al servidor; en cuanto deja de serlo, el temporizador se
/// para solo. `needsPick` y `failed` esperan una acción del usuario y no
/// avanzan por sí solos, así que no cuentan como "vivos" para este
/// propósito, aunque tampoco sean el destino final de la pista.
bool hasLiveAcquisitionRows(List<TrackListItem> items) {
  for (final TrackListItem item in items) {
    switch (item.availability) {
      case Availability.matching:
      case Availability.queued:
      case Availability.downloading:
        return true;
      case Availability.notAvailable:
      case Availability.needsPick:
      case Availability.failed:
      case Availability.available:
        break;
    }
  }
  return false;
}

/// Hay alguna fila que un worker ya hace o está a punto de hacer: `matching`,
/// `downloading`, o `queued` con job propio ([TrackListItem.acquisitionJob]).
/// Es lo único que justifica el sondeo rápido (2 s): una `queued` diferida por
/// cuota o tope diario puede esperar horas y se sondea a la cadencia lenta. Una
/// descarga recién pedida es `queued` con job y dura pocos segundos; sin esta
/// rama pasaría de `queued` a `available` sin que se viera avanzar.
bool hasRunningAcquisitionRows(List<TrackListItem> items) => items.any(
  (TrackListItem item) =>
      item.availability == Availability.matching ||
      item.availability == Availability.downloading ||
      (item.availability == Availability.queued && item.acquisitionJob),
);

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
