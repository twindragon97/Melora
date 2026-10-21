/// El estado de "Needs your pick" contra el servidor real (M12).
///
/// Sustituye a los mocks de `CatalogController.candidatesOf` y al
/// `choosePick` simulado de M0 (retirado en M14 C3b), que M0 construyó para
/// que la pantalla existiera antes que el backend. `candidatesOf` sigue vivo
/// para el resto del prop; esta pantalla ya no lo usa.
///
/// `D-33` y `D-110` punto 1: la confianza se enseña en banda, nunca como
/// porcentaje. Este controlador no calcula ninguna: la banda la decide el
/// servidor y aquí solo se transporta.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/matching_repository.dart';
import '../data/api/matching_responses.dart';
import 'download_sync_store.dart';
import 'session_controller.dart';

/// En qué punto está la pantalla. Cerrado: cada estado dibuja una cosa
/// distinta, y un booleano `isLoading` no distingue "buscando por primera vez"
/// de "ya elegiste y no me enteré".
enum NeedsPickStatus {
  /// Nada pedido todavía.
  idle,

  /// Pidiendo la identificación. **Puede tardar varios segundos**: el servidor
  /// consulta YouTube Music dentro de la petición.
  resolving,

  /// Hay que elegir: `candidates` tiene con qué.
  needsChoice,

  /// Se resolvió sin preguntar, o la elección ya está hecha.
  settled,

  /// Algo falló; `error` dice qué.
  failed,
}

class NeedsPickState {
  const NeedsPickState({
    required this.status,
    required this.trackId,
    required this.resolutionId,
    required this.targetTitle,
    required this.candidates,
    required this.discarded,
    required this.error,
    required this.serverState,
    required this.discardedExpanded,
  });

  const NeedsPickState.initial()
    : status = NeedsPickStatus.idle,
      trackId = null,
      resolutionId = null,
      targetTitle = '',
      candidates = const <MatchCandidateResponse>[],
      discarded = const <MatchCandidateResponse>[],
      error = null,
      serverState = null,
      discardedExpanded = false;

  final NeedsPickStatus status;

  /// A qué pista pertenece lo que hay aquí (`CR-5`).
  ///
  /// Sin esto, el provider es uno global sin dueño: abrir la hoja para la pista
  /// B mientras A estaba resolviendo enseñaba los candidatos de **A** creyendo
  /// que eran de B, y un toque en «None of these» allí descartaba la
  /// resolución de la otra canción. El servidor estaba a salvo —valida
  /// pertenencia y candidato—, pero la persona tomaba una decisión sobre algo
  /// que no estaba mirando.
  final String? trackId;

  final String? resolutionId;
  final String targetTitle;
  final List<MatchCandidateResponse> candidates;
  final List<MatchCandidateResponse> discarded;
  final MatchingErrorCode? error;

  /// El `state` que devolvio el servidor, tal cual.
  ///
  /// `CR-4`: el cliente trataba `needs_your_pick == false` como
  /// «identificada», y `no_candidates`, `transient_failure` e
  /// `insufficient_metadata` tambien llegan con ese `false`. La app decia
  /// «Melora identified this track on its own» para una cancion que no
  /// habia encontrado, y para un fallo de red escondia que reintentar si
  /// servia. El campo llegaba, se parseaba y no se usaba nunca.
  final String? serverState;

  /// `D-110` punto 4: el desplegable de descartadas nace **cerrado**. Es
  /// información para cuando ninguna de las ofrecidas sirve, no lo primero que
  /// hay que leer.
  final bool discardedExpanded;

  NeedsPickState copyWith({
    NeedsPickStatus? status,
    String? trackId,
    String? resolutionId,
    String? targetTitle,
    List<MatchCandidateResponse>? candidates,
    List<MatchCandidateResponse>? discarded,
    MatchingErrorCode? error,
    bool clearError = false,
    String? serverState,
    bool? discardedExpanded,
  }) {
    return NeedsPickState(
      status: status ?? this.status,
      trackId: trackId ?? this.trackId,
      resolutionId: resolutionId ?? this.resolutionId,
      targetTitle: targetTitle ?? this.targetTitle,
      candidates: candidates ?? this.candidates,
      discarded: discarded ?? this.discarded,
      error: clearError ? null : (error ?? this.error),
      serverState: serverState ?? this.serverState,
      discardedExpanded: discardedExpanded ?? this.discardedExpanded,
    );
  }
}

const String _pendingState = 'needs_choice';
const String _expiredState = 'expired';

class NeedsPickController extends Notifier<NeedsPickState> {
  /// Sube en el acto en que el estado se invalida (cierre de sesión o cambio
  /// de servidor), sin esperar a la reconstrucción: ver
  /// `ExternalDownloadController._generation`. Una elección en vuelo de quien
  /// salió no debe escribir en el estado de quien entra.
  int _generation = 0;

  @override
  NeedsPickState build() {
    ref.onDispose(() => _generation++);
    return const NeedsPickState.initial();
  }

  String? _baseUrl() => ref.read(sessionControllerProvider).server?.url;

  /// Pide identificar [trackId] y, si hay que preguntar, carga el expediente.
  ///
  /// Son dos peticiones y no una a propósito: la primera dice **en qué quedó**
  /// y la segunda trae **con qué elegir**. Devolver el expediente entero en la
  /// primera habría obligado a mandarlo también cuando se resuelve sola, que es
  /// el caso normal —28 de 30 medido— y el que no necesita ningún candidato.
  Future<void> start(String trackId) async {
    final String? baseUrl = _baseUrl();
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    // Pedir para otra pista **sustituye** lo que hubiera, en vez de retornar en
    // silencio si la anterior seguía resolviendo (`CR-5`). Aquel `return` mudo
    // dejaba en el estado los candidatos de la pista anterior, y quien abría la
    // hoja los leía como si fueran de ésta.
    state = const NeedsPickState.initial().copyWith(
      status: NeedsPickStatus.resolving,
      trackId: trackId,
    );

    final ResolutionRequestResult result = await ref
        .read(matchingRepositoryProvider)
        .requestResolution(baseUrl: baseUrl, trackId: trackId);

    if (generation != _generation) {
      return;
    }
    // El servidor aplicó la acción aunque el usuario ya mirase otra pista: el
    // suelo sube con la guarda de usuario, no con la de pista (M19 C4j).
    if (result case ResolutionRequestSuccess(:final response)) {
      ref
          .read(downloadSyncStoreProvider.notifier)
          .applyActionResponse(version: response.version, rows: true);
    }
    // La respuesta de una pista que ya no es la vigente se tira. Sin esto, una
    // petición lenta de A aterrizaría encima del estado de B.
    if (state.trackId != trackId) {
      return;
    }

    switch (result) {
      case ResolutionRequestFailure(:final code):
        state = state.copyWith(status: NeedsPickStatus.failed, error: code);
      case ResolutionRequestSuccess(:final response):
        if (!response.needsYourPick) {
          // No hay nada que preguntar, y pedir el expediente sería una
          // petición para no enseñar nada. Pero **en qué quedó** se guarda:
          // `needs_your_pick == false` también lo devuelven `no_candidates`,
          // `transient_failure` e `insufficient_metadata`, y tratarlos todos
          // como «identificada» hacía que la app dijera que había identificado
          // una canción que no encontró (`CR-4`).
          state = state.copyWith(
            status: NeedsPickStatus.settled,
            resolutionId: response.id,
            serverState: response.state,
          );
          return;
        }
        // El identificador solo falta cuando no hay que preguntar, asi que
        // llegar aqui sin el seria un servidor incoherente: se trata como
        // respuesta invalida en vez de reventar al castear.
        final String? resolutionId = response.id;
        if (resolutionId == null) {
          state = state.copyWith(
            status: NeedsPickStatus.failed,
            error: MatchingErrorCode.invalidResponse,
          );
          return;
        }
        await _loadDossier(baseUrl, resolutionId, trackId, generation);
    }
  }

  /// Abre el expediente de una resolución que **ya existe** (fila `needs_pick`
  /// de Descargas, que trae `resolution_id`): no hay que pedir identificar la
  /// pista, solo leer el expediente. [trackId] es nulo en filas sin pista.
  Future<void> startFromResolution(
    String resolutionId, {
    required String? trackId,
  }) async {
    final String? baseUrl = _baseUrl();
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    state = const NeedsPickState.initial().copyWith(
      status: NeedsPickStatus.resolving,
      trackId: trackId,
    );
    await _loadDossier(baseUrl, resolutionId, trackId, generation);
  }

  Future<void> _loadDossier(
    String baseUrl,
    String resolutionId,
    String? trackId,
    int generation,
  ) async {
    final ResolutionReadResult result = await ref
        .read(matchingRepositoryProvider)
        .readResolution(baseUrl: baseUrl, resolutionId: resolutionId);

    if (generation != _generation || state.trackId != trackId) {
      return;
    }

    switch (result) {
      case ResolutionReadFailure(:final code):
        state = state.copyWith(status: NeedsPickStatus.failed, error: code);
      case ResolutionReadSuccess(:final response):
        // Un expediente que ya no está pendiente, o que al leerse se quedó sin
        // elegibles, no tiene nada que elegir: se cierra con su estado real en
        // vez de abrir una hoja vacía (ADR-0020 §4.1.6 punto 4).
        if (response.state != _pendingState || response.candidates.isEmpty) {
          state = state.copyWith(
            status: NeedsPickStatus.settled,
            resolutionId: response.id,
            serverState: response.state == _pendingState
                ? _expiredState
                : response.state,
            clearError: true,
          );
          return;
        }
        state = state.copyWith(
          status: NeedsPickStatus.needsChoice,
          resolutionId: response.id,
          targetTitle: response.targetTitle,
          candidates: response.candidates,
          discarded: response.discarded,
          clearError: true,
        );
    }
  }

  /// Elige [videoId], o marca "ninguna de éstas" con `null`.
  ///
  /// Devuelve `true` cuando el servidor aceptó, para que la pantalla sepa si
  /// cerrar la hoja. Un `409` —alguien eligió desde otro dispositivo— **no** es
  /// un fallo que haya que reintentar: la decisión está tomada, así que la
  /// pantalla pasa a `settled` y se cierra. Es lo único que se lo cuenta
  /// mientras no exista el canal de eventos (`D-107`, M19).
  ///
  /// Devuelve `null` (`bool?`, el cambio mínimo) cuando el resultado se **descartó** porque el estado ya
  /// no es el de esta elección (otra pista, otra sesión): la pantalla no debe
  /// avisar ni cerrar nada, porque lo que ve ahora no es lo que se eligió.
  Future<bool?> choose(String? videoId) async {
    final String? baseUrl = _baseUrl();
    final String? resolutionId = state.resolutionId;
    if (baseUrl == null || resolutionId == null) {
      return false;
    }
    final String? trackId = state.trackId;
    final int generation = _generation;

    final ChoiceResult result = await ref
        .read(matchingRepositoryProvider)
        .choose(baseUrl: baseUrl, resolutionId: resolutionId, videoId: videoId);

    if (generation != _generation) {
      return null;
    }
    if (result case ChoiceSuccess(:final response)) {
      ref
          .read(downloadSyncStoreProvider.notifier)
          .applyActionResponse(version: response.version, rows: true);
    }
    // Si mientras volaba se abrió otra pista, este resultado es de la anterior:
    // no se aplica a la lista ni al estado de la nueva.
    if (state.trackId != trackId) {
      return null;
    }

    switch (result) {
      case ChoiceSuccess():
        state = state.copyWith(
          status: NeedsPickStatus.settled,
          clearError: true,
        );
        return true;
      case ChoiceFailure(:final code, state: final serverState):
        if (code == MatchingErrorCode.versionTakenByOtherTrack) {
          if (serverState != null && serverState != _pendingState) {
            state = state.copyWith(
              status: NeedsPickStatus.settled,
              serverState: serverState,
              error: code,
            );
            return false;
          }
          // Sigue pendiente, con una fila menos: se recarga para no ofrecer la
          // versión ocupada, y el error se conserva para decir por qué. La
          // versión ocupada sale de la lista local antes de recargar, para que
          // siga fuera aunque la recarga falle: el motivo que el usuario ve es
          // el del 409, no el de la recarga.
          final List<MatchCandidateResponse> withoutTaken = <MatchCandidateResponse>[
            for (final MatchCandidateResponse candidate in state.candidates)
              if (candidate.videoId != videoId) candidate,
          ];
          await _loadDossier(baseUrl, resolutionId, trackId, generation);
          if (generation != _generation || state.trackId != trackId) {
            return null;
          }
          if (state.status == NeedsPickStatus.needsChoice) {
            state = state.copyWith(error: code);
          } else if (state.status == NeedsPickStatus.failed) {
            // Sin ninguna otra versión no hay hoja que enseñar (ADR-0020
            // §4.1.6 punto 4): se cierra con `expired`, conservando el 409.
            state = withoutTaken.isEmpty
                ? state.copyWith(
                    status: NeedsPickStatus.settled,
                    serverState: _expiredState,
                    error: code,
                  )
                : state.copyWith(
                    status: NeedsPickStatus.needsChoice,
                    candidates: withoutTaken,
                    error: code,
                  );
          }
          return false;
        }
        if (code == MatchingErrorCode.notPending) {
          state = state.copyWith(status: NeedsPickStatus.settled, error: code);
          return true;
        }
        state = state.copyWith(status: NeedsPickStatus.failed, error: code);
        return false;
    }
  }

  /// Abre o cierra el desplegable de descartadas.
  void toggleDiscarded() {
    state = state.copyWith(discardedExpanded: !state.discardedExpanded);
  }
}

final NotifierProvider<NeedsPickController, NeedsPickState>
needsPickControllerProvider =
    NotifierProvider<NeedsPickController, NeedsPickState>(
      NeedsPickController.new,
    );
