/// Controlador de las relaciones del usuario con el catálogo (M10 C2,
/// `m10-saves.md` §2.5): pistas likeadas, álbumes guardados y artistas
/// seguidos, respaldado por [LibrarySavesRepository].
///
/// - **Superposición optimista por entidad**: `Map<id, bool>` por relación. La
///   verdad de una fila es `override ?? row.userState`; las pantallas leen el
///   override de aquí y el servidor sólo decide lo que el override no cubre.
///   El override no vive toda la sesión: cuando llega una lectura del servidor
///   enviada después de la última escritura de la entidad, y sin escrituras
///   pendientes, se iguala a ella ([beginServerRead], `adoptServer*`; D-195).
/// - **Vuelta atrás sólo del cambio fallido**: si una escritura falla, vuelve
///   la entidad al último valor que el servidor confirmó (o desaparece el
///   override) y se avisa. Las otras entidades no se tocan. Si hay otra
///   escritura de la misma entidad detrás en la cola, no se revierte ni se avisa:
///   la decide esa última, que es lo que el usuario quiso al final.
/// - **Escrituras de una misma entidad en fila**: dos toques rápidos
///   like/unlike salen en orden y acaban en el estado del último toque; sin
///   fila, el `DELETE` podía adelantar al `PUT` y dejar el estado cruzado.
/// - **Una escritura en vuelo gana a una relectura** (lección de M9): una
///   respuesta de resumen o de `contains` enviada antes de la escritura, o
///   recibida mientras hay una pendiente, se descarta. Al vaciarse la cola se
///   vuelve a pedir el resumen.
/// - **Resumen con ajuste optimista**: cada toque suma o resta uno al contador;
///   la relectura lo corrige.
/// - Sin sesión no hay estado: se vacía al cerrarla y ninguna respuesta de la
///   sesión anterior se aplica ni avisa (generación, como `PlaylistsController`).
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/library_saves_repository.dart';
import '../domain/session.dart';
import '../ui/strings/app_strings.dart';
import 'playback_controller.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

class LibrarySavesState {
  const LibrarySavesState({
    this.summary,
    this.summaryError,
    this.likedOverrides = const <String, bool>{},
    this.savedAlbumOverrides = const <String, bool>{},
    this.followedArtistOverrides = const <String, bool>{},
    this.followedExternalArtistOverrides = const <String, bool>{},
    this.savedExternalAlbumOverrides = const <String, bool>{},
  });

  /// `null` hasta que llega el primer resumen: distingue «sin cargar» de «0».
  final LibrarySummary? summary;
  final LibrarySavesErrorCode? summaryError;

  /// `true` = el usuario la tiene, `false` = ya no; ausente = el controlador no
  /// sabe y manda lo que diga la fila.
  final Map<String, bool> likedOverrides;
  final Map<String, bool> savedAlbumOverrides;
  final Map<String, bool> followedArtistOverrides;

  /// Externos (M10 §7.3, §7.13), por `browse_id` del proveedor. Mapas aparte de
  /// los del catálogo: un `browse_id` y un id de catálogo no comparten espacio.
  final Map<String, bool> followedExternalArtistOverrides;
  final Map<String, bool> savedExternalAlbumOverrides;

  /// Artistas seguidos para el contador de Library: catálogo más externos sin
  /// pareja. El servidor ya excluye de `followed_external_artists` los que son
  /// un artista seguido del catálogo (§7.3b), así que sumar no cuenta doble.
  /// `null` hasta que llega el resumen.
  int? get followedArtistsTotal {
    final LibrarySummary? current = summary;
    return current == null
        ? null
        : current.followedArtists + current.followedExternalArtists;
  }

  /// Álbumes guardados para el contador de Library: catálogo más externos.
  int? get savedAlbumsTotal {
    final LibrarySummary? current = summary;
    return current == null
        ? null
        : current.savedAlbums + current.savedExternalAlbums;
  }

  /// Si el usuario sigue al artista externo [browseId]: el override manda sobre
  /// lo que decía la fila ([rowSaysFollowed], su `user_state`).
  bool isFollowingExternal(String browseId, {required bool rowSaysFollowed}) =>
      followedExternalArtistOverrides[browseId] ?? rowSaysFollowed;

  /// Lo mismo para guardar el álbum externo [browseId].
  bool isSavedExternal(String browseId, {required bool rowSaysSaved}) =>
      savedExternalAlbumOverrides[browseId] ?? rowSaysSaved;

  /// Si le gusta la pista: lo que el usuario acaba de hacer manda sobre lo que
  /// decía la fila cuando se cargó ([rowSaysLiked], su `user_state`).
  bool isTrackLiked(String trackId, {required bool rowSaysLiked}) =>
      likedOverrides[trackId] ?? rowSaysLiked;

  LibrarySavesState copyWith({
    LibrarySummary? summary,
    LibrarySavesErrorCode? summaryError,
    bool clearSummaryError = false,
    Map<String, bool>? likedOverrides,
    Map<String, bool>? savedAlbumOverrides,
    Map<String, bool>? followedArtistOverrides,
    Map<String, bool>? followedExternalArtistOverrides,
    Map<String, bool>? savedExternalAlbumOverrides,
  }) {
    return LibrarySavesState(
      summary: summary ?? this.summary,
      summaryError: clearSummaryError
          ? null
          : (summaryError ?? this.summaryError),
      likedOverrides: likedOverrides ?? this.likedOverrides,
      savedAlbumOverrides: savedAlbumOverrides ?? this.savedAlbumOverrides,
      followedArtistOverrides:
          followedArtistOverrides ?? this.followedArtistOverrides,
      followedExternalArtistOverrides:
          followedExternalArtistOverrides ??
          this.followedExternalArtistOverrides,
      savedExternalAlbumOverrides:
          savedExternalAlbumOverrides ?? this.savedExternalAlbumOverrides,
    );
  }
}

/// Lo que hay que saber de cuándo salió una lectura: el reloj de escrituras, la
/// sesión y el orden de salida entre lecturas (`order`: el reloj de escrituras
/// no distingue dos lecturas con ninguna escritura entre medias). Se toma con
/// `beginServerRead` antes de enviar la petición.
typedef ServerReadTicket = ({int clock, int generation, int order});

enum _Relation {
  likedTrack('track'),
  savedAlbum('album'),
  followedArtist('artist'),
  followedExternalArtist('ytm-artist'),
  savedExternalAlbum('ytm-album');

  const _Relation(this.keyPrefix);

  final String keyPrefix;
}

class LibrarySavesController extends Notifier<LibrarySavesState> {
  /// Sube al cerrar sesión: una respuesta de otro usuario nunca entra.
  int _generation = 0;

  /// Cola de escrituras por entidad (`<relación>:<id>`).
  final Map<String, Future<void>> _writeChains = <String, Future<void>>{};

  /// Valor de [_writeClock] en la última vez que una escritura de la entidad se
  /// encoló o terminó. Una lectura enviada antes (con un [ServerReadTicket] de
  /// reloj menor) trae un estado viejo.
  final Map<String, int> _writeEpochs = <String, int>{};
  int _writeClock = 0;
  final Map<String, int> _pendingWrites = <String, int>{};
  int _pendingTotal = 0;

  /// Lo mismo para el resumen, que cualquier escritura toca.
  int _summaryEpoch = 0;

  /// Último valor que el servidor confirmó para la entidad: a él vuelve un
  /// fallo. Ausente = no se ha confirmado nada y se retira el override.
  final Map<String, bool> _confirmed = <String, bool>{};

  /// Número de salida de la lectura más reciente adoptada por entidad: una
  /// respuesta anterior que llega tarde no pisa a una posterior. Como
  /// [_confirmed], sólo guarda entidades con override. [_readOrder] nunca baja,
  /// ni al cambiar de sesión.
  final Map<String, int> _lastAdoptedReadOrder = <String, int>{};
  int _readOrder = 0;

  /// Suma de lo que se ha ajustado al contador por escrituras de la entidad
  /// que aún no han salido bien: es lo que hay que deshacer si falla la última.
  final Map<String, int> _outstandingDelta = <String, int>{};

  @override
  LibrarySavesState build() {
    ref.onDispose(_forgetSession);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      final bool isAuthenticated = next.phase == ConnectionPhase.authenticated;
      if (wasAuthenticated && !isAuthenticated) {
        _clearForSessionEnd();
      } else if (!wasAuthenticated && isAuthenticated) {
        unawaited(reloadSummary());
      }
    });
    // El `Track` del reproductor no trae `userState`: al cambiar de pista se
    // pregunta aquí, en un único sitio, y no en cada corazón (la barra y el
    // panel de escritorio, o el mini y el reproductor, pedirían dos veces).
    ref.listen<String?>(
      playbackControllerProvider.select(
        (PlaybackSessionState playback) => playback.currentTrackId,
      ),
      (String? previous, String? next) => _refreshLikedOfPlaying(),
    );
    if (ref.read(sessionControllerProvider).phase ==
        ConnectionPhase.authenticated) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(reloadSummary);
    }
    // Si ya suena algo cuando se construye (el primer corazón que lo lee),
    // el cambio de pista ya pasó.
    Future<void>.microtask(_refreshLikedOfPlaying);
    return const LibrarySavesState();
  }

  /// Pide `contains` de la pista que suena, salvo que sea externa (sin id de
  /// catálogo, D-188) o no suene nada.
  Future<void> _refreshLikedOfPlaying() async {
    if (!ref.mounted) {
      return;
    }
    final PlaybackSessionState playback = ref.read(playbackControllerProvider);
    final String? trackId = playback.currentTrackId;
    if (trackId == null || (playback.track?.isExternal ?? false)) {
      return;
    }
    await refreshLiked(<String>[trackId]);
  }

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;
  LibrarySavesRepository get _repository =>
      ref.read(librarySavesRepositoryProvider);

  /// Cuántas entidades tienen anotado su último valor confirmado: debe seguir
  /// el número de overrides y escrituras, no el de filas leídas.
  @visibleForTesting
  int get confirmedEntryCount => _confirmed.length;

  /// Generación de la sesión: quien espera al servidor la captura antes.
  int get sessionGeneration => _generation;

  /// Vuelve a pedir el resumen. Si falla, lo cargado se queda. Se descarta
  /// (sin error) si una escritura lo ha tocado o sigue en vuelo: al vaciarse la
  /// cola se pide otra vez.
  Future<void> reloadSummary() async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final int epochWhenSent = _summaryEpoch;
    final LibrarySavesResult<LibrarySummary> result = await _repository.summary(
      baseUrl: baseUrl,
    );
    if (!_isCurrent(generation) ||
        epochWhenSent != _summaryEpoch ||
        _pendingTotal > 0) {
      return;
    }
    switch (result) {
      case LibrarySavesSuccess(:final value):
        state = state.copyWith(summary: value, clearSummaryError: true);
      case LibrarySavesFailure(:final code):
        state = state.copyWith(summaryError: code);
    }
  }

  /// Pregunta al servidor cuáles de [trackIds] (hasta [maxContainsIds]) están
  /// likeadas y lo adopta como override. Es lo que usa el reproductor, cuya
  /// pista no trae `userState`. Una pista con escritura pendiente o tocada desde
  /// que salió la petición no se adopta. Si falla no se avisa: el corazón queda
  /// como estaba y no es una acción del usuario.
  Future<void> refreshLiked(List<String> trackIds) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final ServerReadTicket ticket = beginServerRead();
    final LibrarySavesResult<Map<String, bool>> result = await _repository
        .likedContains(baseUrl: baseUrl, trackIds: trackIds);
    switch (result) {
      case LibrarySavesFailure():
        return;
      case LibrarySavesSuccess(:final value):
        // Un id que no se pidió no se adopta, aunque el servidor lo mande.
        _adoptServerState(
          _Relation.likedTrack,
          <String, bool>{
            for (final MapEntry<String, bool> entry in value.entries)
              if (trackIds.contains(entry.key)) entry.key: entry.value,
          },
          ticket,
          createMissing: true,
        );
    }
  }

  /// Punto único por el que entra lo que el servidor dice de las relaciones del
  /// usuario (D-195): quien lee ([LikedSongsController], los índices, las
  /// páginas de álbum y artista...) toma un [ServerReadTicket] **antes** de
  /// enviar la petición y, al recibir la respuesta, adopta los valores.
  ///
  /// Un override confirmado ya no vive toda la sesión: cubre la escritura en
  /// vuelo y su confirmación hasta que llega una lectura enviada después de la
  /// última escritura de esa entidad. Entonces manda el servidor, que puede
  /// haber cambiado desde otro dispositivo.
  ServerReadTicket beginServerRead() =>
      (clock: _writeClock, generation: _generation, order: ++_readOrder);

  void adoptServerLiked(Map<String, bool> values, ServerReadTicket ticket) =>
      _adoptServerState(_Relation.likedTrack, values, ticket);

  void adoptServerSavedAlbums(
    Map<String, bool> values,
    ServerReadTicket ticket,
  ) => _adoptServerState(_Relation.savedAlbum, values, ticket);

  void adoptServerFollowedArtists(
    Map<String, bool> values,
    ServerReadTicket ticket,
  ) => _adoptServerState(_Relation.followedArtist, values, ticket);

  void adoptServerFollowedExternalArtists(
    Map<String, bool> values,
    ServerReadTicket ticket,
  ) => _adoptServerState(_Relation.followedExternalArtist, values, ticket);

  void adoptServerSavedExternalAlbums(
    Map<String, bool> values,
    ServerReadTicket ticket,
  ) => _adoptServerState(_Relation.savedExternalAlbum, values, ticket);

  /// No se retira el override: se iguala al valor del servidor. Así las filas
  /// que otras pantallas cargaron antes (con su `user_state` viejo) coinciden
  /// con la lectura. Sólo se toca lo que ya tenía override y difiere: leer una
  /// lista de mil filas no reconstruye el estado mil veces.
  /// [createMissing] crea además el override que no existía: lo necesita el
  /// corazón del reproductor, que no tiene fila de donde leer.
  void _adoptServerState(
    _Relation relation,
    Map<String, bool> values,
    ServerReadTicket ticket, {
    bool createMissing = false,
  }) {
    if (!_isCurrent(ticket.generation)) {
      return;
    }
    Map<String, bool>? adopted;
    for (final MapEntry<String, bool> entry in values.entries) {
      final String key = _key(relation, entry.key);
      final bool writtenSinceSent = (_writeEpochs[key] ?? 0) > ticket.clock;
      if (writtenSinceSent || (_pendingWrites[key] ?? 0) > 0) {
        continue;
      }
      final Map<String, bool> current = adopted ?? _overridesOf(relation);
      // Sin override no hay nada que igualar ni a lo que volver tras un fallo:
      // anotar cada fila leída haría crecer los mapas con el tamaño de la
      // biblioteca.
      if (!createMissing && !current.containsKey(entry.key)) {
        continue;
      }
      if ((_lastAdoptedReadOrder[key] ?? 0) > ticket.order) {
        continue;
      }
      _lastAdoptedReadOrder[key] = ticket.order;
      _confirmed[key] = entry.value;
      if (current[entry.key] != entry.value) {
        adopted = <String, bool>{...current, entry.key: entry.value};
      }
    }
    if (adopted != null) {
      _replaceOverrides(relation, adopted);
    }
  }

  /// Las seis escrituras devuelven `null` si salieron bien (o si ya no
  /// importan porque la sesión cambió) y el código del fallo si no. El aviso lo
  /// da el propio controlador, una vez por cambio fallido.
  Future<LibrarySavesErrorCode?> like(String trackId) =>
      _write(_Relation.likedTrack, trackId, wanted: true);

  Future<LibrarySavesErrorCode?> unlike(String trackId) =>
      _write(_Relation.likedTrack, trackId, wanted: false);

  Future<LibrarySavesErrorCode?> saveAlbum(String albumId) =>
      _write(_Relation.savedAlbum, albumId, wanted: true);

  Future<LibrarySavesErrorCode?> unsaveAlbum(String albumId) =>
      _write(_Relation.savedAlbum, albumId, wanted: false);

  Future<LibrarySavesErrorCode?> followArtist(String artistId) =>
      _write(_Relation.followedArtist, artistId, wanted: true);

  Future<LibrarySavesErrorCode?> unfollowArtist(String artistId) =>
      _write(_Relation.followedArtist, artistId, wanted: false);

  /// Externos: la clave es el `browse_id`. Dejar de seguir a un externo que es
  /// pareja de un artista seguido del catálogo borra las dos relaciones en el
  /// servidor (§7.3b); las listas fusionadas lo reflejan al momento sin otra
  /// escritura (`mergeLibraryArtists`).
  Future<LibrarySavesErrorCode?> followExternalArtist(String browseId) =>
      _write(_Relation.followedExternalArtist, browseId, wanted: true);

  Future<LibrarySavesErrorCode?> unfollowExternalArtist(String browseId) =>
      _write(_Relation.followedExternalArtist, browseId, wanted: false);

  Future<LibrarySavesErrorCode?> saveExternalAlbum(String browseId) =>
      _write(_Relation.savedExternalAlbum, browseId, wanted: true);

  Future<LibrarySavesErrorCode?> unsaveExternalAlbum(String browseId) =>
      _write(_Relation.savedExternalAlbum, browseId, wanted: false);

  Future<LibrarySavesErrorCode?> _write(
    _Relation relation,
    String id, {
    required bool wanted,
  }) {
    final String key = _key(relation, id);
    final int generation = _generation;

    // Optimista: el override y el contador cambian al momento. Sin override
    // previo se supone que la fila decía lo contrario: la interfaz sólo ofrece
    // dar like a lo que no lo tiene, y la relectura corrige si no fue así.
    final bool? before = _overridesOf(relation)[id];
    final int delta = before == wanted ? 0 : (wanted ? 1 : -1);
    _setOverride(relation, id, wanted);
    _adjustSummary(relation, delta);
    _outstandingDelta[key] = (_outstandingDelta[key] ?? 0) + delta;
    _noteWrite(key);
    _pendingWrites[key] = (_pendingWrites[key] ?? 0) + 1;
    _pendingTotal++;

    final Future<void> previous = _writeChains[key] ?? Future<void>.value();
    final Completer<LibrarySavesErrorCode?> outcome =
        Completer<LibrarySavesErrorCode?>();
    _writeChains[key] = previous.then((_) async {
      // La sesión cambió mientras esperaba turno: no se manda con la del nuevo
      // usuario ni se toca su estado.
      if (!_isCurrent(generation)) {
        outcome.complete(null);
        return;
      }
      final LibrarySavesErrorCode? failure = await _send(relation, id, wanted);
      if (!_isCurrent(generation)) {
        outcome.complete(null);
        return;
      }
      _finishWrite(
        relation,
        id,
        wanted: wanted,
        delta: delta,
        failure: failure,
      );
      outcome.complete(failure);
    });
    return outcome.future;
  }

  Future<LibrarySavesErrorCode?> _send(
    _Relation relation,
    String id,
    bool wanted,
  ) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return LibrarySavesErrorCode.unexpected;
    }
    try {
      final LibrarySavesResult<Object?> result = switch ((relation, wanted)) {
        (_Relation.likedTrack, true) => await _repository.likeTrack(
          baseUrl: baseUrl,
          trackId: id,
        ),
        (_Relation.likedTrack, false) => await _repository.unlikeTrack(
          baseUrl: baseUrl,
          trackId: id,
        ),
        (_Relation.savedAlbum, true) => await _repository.saveAlbum(
          baseUrl: baseUrl,
          albumId: id,
        ),
        (_Relation.savedAlbum, false) => await _repository.unsaveAlbum(
          baseUrl: baseUrl,
          albumId: id,
        ),
        (_Relation.followedArtist, true) => await _repository.followArtist(
          baseUrl: baseUrl,
          artistId: id,
        ),
        (_Relation.followedArtist, false) => await _repository.unfollowArtist(
          baseUrl: baseUrl,
          artistId: id,
        ),
        (_Relation.followedExternalArtist, true) =>
          await _repository.followExternalArtist(
            baseUrl: baseUrl,
            browseId: id,
          ),
        (_Relation.followedExternalArtist, false) =>
          await _repository.unfollowExternalArtist(
            baseUrl: baseUrl,
            browseId: id,
          ),
        (_Relation.savedExternalAlbum, true) =>
          await _repository.saveExternalAlbum(baseUrl: baseUrl, browseId: id),
        (_Relation.savedExternalAlbum, false) =>
          await _repository.unsaveExternalAlbum(
            baseUrl: baseUrl,
            browseId: id,
          ),
      };
      return switch (result) {
        LibrarySavesSuccess() => null,
        LibrarySavesFailure(:final code) => code,
      };
    } catch (error) {
      // Sin datos del error: puede traer rutas o ids del servidor. Si se
      // propagara, la cola de la entidad se quedaría colgada para siempre.
      debugPrint('library_saves: escritura fallida (${error.runtimeType})');
      return LibrarySavesErrorCode.unexpected;
    }
  }

  void _finishWrite(
    _Relation relation,
    String id, {
    required bool wanted,
    required int delta,
    required LibrarySavesErrorCode? failure,
  }) {
    final String key = _key(relation, id);
    _pendingWrites[key] = _pendingWrites[key]! - 1;
    _pendingTotal--;
    _noteWrite(key);
    if (failure == null) {
      _confirmed[key] = wanted;
      _outstandingDelta[key] = (_outstandingDelta[key] ?? 0) - delta;
    }
    if (_pendingWrites[key] == 0) {
      if (failure != null) {
        _revert(relation, id, failure);
      }
      _outstandingDelta[key] = 0;
    }
    if (_pendingTotal == 0) {
      unawaited(reloadSummary());
    }
  }

  /// Devuelve la entidad a lo último que el servidor confirmó, deshace lo que
  /// el contador había ajustado por escrituras que no salieron, y avisa.
  void _revert(_Relation relation, String id, LibrarySavesErrorCode failure) {
    final String key = _key(relation, id);
    final bool? confirmed = _confirmed[key];
    if (confirmed == null) {
      _removeOverride(relation, id);
    } else {
      _setOverride(relation, id, confirmed);
    }
    _adjustSummary(relation, -(_outstandingDelta[key] ?? 0));
    ref
        .read(toastControllerProvider.notifier)
        .show(_failureMessage(failure));
  }

  String _failureMessage(LibrarySavesErrorCode failure) => switch (failure) {
    LibrarySavesErrorCode.importCapReached => AppStrings.albumImportCapReached,
    LibrarySavesErrorCode.notImportable => AppStrings.albumNotImportable,
    _ => AppStrings.libraryUpdateFailed,
  };

  void _clearForSessionEnd() {
    _forgetSession();
    state = const LibrarySavesState();
  }

  /// Olvida todo lo que era del usuario que se va. Corre también al invalidarse
  /// el provider (`ref.onDispose`): invalidar no crea un `Notifier` nuevo, así
  /// que sin esto los campos, y la cola de escrituras de A, pasarían a B, y el
  /// aviso de sesión cerrada nunca llega porque la invalidación va antes del
  /// cambio de estado. La generación sólo sube: los tickets de
  /// [beginServerRead] y [_isCurrent] dependen de ello.
  void _forgetSession() {
    _generation++;
    _writeChains.clear();
    _writeEpochs.clear();
    _pendingWrites.clear();
    _pendingTotal = 0;
    _summaryEpoch++;
    _confirmed.clear();
    _lastAdoptedReadOrder.clear();
    _outstandingDelta.clear();
  }

  Map<String, bool> _overridesOf(_Relation relation) => switch (relation) {
    _Relation.likedTrack => state.likedOverrides,
    _Relation.savedAlbum => state.savedAlbumOverrides,
    _Relation.followedArtist => state.followedArtistOverrides,
    _Relation.followedExternalArtist => state.followedExternalArtistOverrides,
    _Relation.savedExternalAlbum => state.savedExternalAlbumOverrides,
  };

  void _setOverride(_Relation relation, String id, bool value) {
    _replaceOverrides(relation, <String, bool>{
      ..._overridesOf(relation),
      id: value,
    });
  }

  void _removeOverride(_Relation relation, String id) {
    _replaceOverrides(
      relation,
      <String, bool>{..._overridesOf(relation)}..remove(id),
    );
  }

  void _replaceOverrides(_Relation relation, Map<String, bool> overrides) {
    state = switch (relation) {
      _Relation.likedTrack => state.copyWith(likedOverrides: overrides),
      _Relation.savedAlbum => state.copyWith(savedAlbumOverrides: overrides),
      _Relation.followedArtist => state.copyWith(
        followedArtistOverrides: overrides,
      ),
      _Relation.followedExternalArtist => state.copyWith(
        followedExternalArtistOverrides: overrides,
      ),
      _Relation.savedExternalAlbum => state.copyWith(
        savedExternalAlbumOverrides: overrides,
      ),
    };
  }

  /// Sin resumen cargado no hay nada que ajustar: llegará ya correcto.
  void _adjustSummary(_Relation relation, int delta) {
    final LibrarySummary? summary = state.summary;
    _summaryEpoch++;
    if (summary == null || delta == 0) {
      return;
    }
    int adjusted(int count) => count + delta < 0 ? 0 : count + delta;
    state = state.copyWith(
      summary: LibrarySummary(
        likedTracks: relation == _Relation.likedTrack
            ? adjusted(summary.likedTracks)
            : summary.likedTracks,
        playlists: summary.playlists,
        savedAlbums: relation == _Relation.savedAlbum
            ? adjusted(summary.savedAlbums)
            : summary.savedAlbums,
        followedArtists: relation == _Relation.followedArtist
            ? adjusted(summary.followedArtists)
            : summary.followedArtists,
        followedExternalArtists: relation == _Relation.followedExternalArtist
            ? adjusted(summary.followedExternalArtists)
            : summary.followedExternalArtists,
        savedExternalAlbums: relation == _Relation.savedExternalAlbum
            ? adjusted(summary.savedExternalAlbums)
            : summary.savedExternalAlbums,
      ),
    );
  }

  void _noteWrite(String key) {
    _writeEpochs[key] = ++_writeClock;
    _summaryEpoch++;
  }

  String _key(_Relation relation, String id) => '${relation.keyPrefix}:$id';

  bool _isCurrent(int generation) => ref.mounted && generation == _generation;
}

final NotifierProvider<LibrarySavesController, LibrarySavesState>
librarySavesControllerProvider =
    NotifierProvider<LibrarySavesController, LibrarySavesState>(
      LibrarySavesController.new,
    );
