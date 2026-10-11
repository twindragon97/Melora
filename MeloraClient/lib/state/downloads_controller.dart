/// Controlador de descargas: lo que pertenece **al usuario** sobre la
/// adquisición de audio (`m0-client-architecture.md` §6, bloque B3c):
/// sus solicitudes, sus `BulkDownloadRequest` y las relaciones entre
/// ambos. El estado **global** (qué pistas se están descargando en la
/// instancia y quién las ha pedido) sigue viviendo en `CatalogController`;
/// este controlador lo pide prestado a través de sus mutadores
/// (`addJobRequester`, `removeJobRequester`, `setJobAvailability`,
/// `setJobProgress`, `completeJob`).
///
/// Este controlador no recibe `userId` en su API pública: toma el de la
/// sesión iniciada. Es el mismo `User.id` que las pantallas pasan como
/// `viewerUserId` al proyectar la privacidad de `D-83`; si aquí se usara
/// otro identificador, las descargas propias se proyectarían como ajenas.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
///
/// **SIMULACIÓN.** Desde M13, el botón Download de una pista suelta ya no
/// pasa por aquí: identifica y pide de verdad contra el servidor
/// (`detail_scaffold.dart._requestRealDownload`, `data/api/downloads_
/// repository.dart`). Todo lo demás en esta clase sigue siendo el mock de
/// la fase de prototipo -- estado en memoria, ningún byte real movido --
/// marcado método a método con el milestone que lo hará real:
///
/// - Lotes (`downloadAll`, `cancelBulk`) y reordenar (`reorderBulk`): M14.
/// - Progreso por temporizador (`advanceSimulatedProgress` y lo que
///   promueve/avanza pistas): M16.
/// - `requestDownload`, `retry`, `choosePick`, `cancelRequest`: sin fecha
///   todavía. Sirven al resto del prototipo (bulks, reintentos, "Needs your
///   pick" de M0) y ninguno toca la red.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/download.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import '../mock/mock_catalog.dart' as mock_catalog;
import '../mock/mock_clock.dart';
import 'catalog_controller.dart';
import 'session_controller.dart';

/// Solicitudes con las que arranca el usuario.
///
/// Salen de los mismos solicitantes que usa el catálogo: si una pista figura
/// como pedida por él (y por eso las listas enseñan su progreso), también está
/// en su pantalla de descargas. Antes la lista arrancaba vacía y las dos cosas
/// se contradecían. Los tests de reglas la sustituyen por una lista vacía.
final Provider<List<DownloadRequest>> initialDownloadRequestsProvider =
    Provider<List<DownloadRequest>>((Ref ref) {
      final String userId = ref.watch(sessionControllerProvider).user?.id ?? '';
      return <DownloadRequest>[
        for (final MapEntry<String, Set<String>> entry
            in mock_catalog.requestersByTrackId.entries)
          if (entry.value.contains(userId))
            DownloadRequest(
              id: 'request-seed-${entry.key}',
              trackId: entry.key,
              requestedByUserId: userId,
              requestedAt: MockClock.hoursAgo(1),
            ),
      ];
    });

/// Cuántas descargas puede haber `downloading` **a la vez en toda la
/// instancia**. Esto es una cuota de **solicitudes activas**, nunca del
/// tamaño de un bulk (regla 5 de `D-82` §7): un `downloadAll` de 500
/// pistas se acepta entero y en cola; esta cuota solo limita cuántas de
/// ellas progresan a `downloading` simultáneamente.
const int maxConcurrentActiveDownloads = 3;

/// Avance de `percent` por cada tick simulado. Con este paso, una
/// descarga tarda 4 ticks en completarse.
const double _progressStepPerTick = 0.25;

/// Tamaño y velocidad simulados de cualquier descarga, deterministas y
/// documentados como tales (`m0-client-architecture.md` §1.3): el mock no
/// puede inventar bytes reales, así que declara explícitamente que son de
/// mentira.
const int _simulatedTotalBytes = 8 * 1000 * 1000;
const double _simulatedBytesPerSecond = 2 * 1000 * 1000;

/// Intervalo real entre ticks automáticos en producción. En tests se
/// invalida vía [downloadTickSchedulerProvider] y se avanza a mano con
/// [DownloadsController.advanceSimulatedProgress].
const Duration downloadTickInterval = Duration(milliseconds: 500);

/// Planifica los ticks de progreso simulado. Mismo patrón que
/// `toast_controller.dart`: en producción se apoya en un `Timer` real: en
/// tests se sustituye por un planificador que no dispara nada, y el test
/// llama a [DownloadsController.advanceSimulatedProgress] directamente
/// para tener control total y determinista del avance.
///
/// Devuelve cómo pararlo. Es un pulso periódico: sin cancelador seguiría
/// latiendo después de desecharse el controlador (y llamando a un `Notifier`
/// muerto) en cada hot restart y en cada test que no lo sustituya.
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

/// Resultado explícito de una acción que solo tiene sentido en un estado
/// concreto (`D-82` §9): llamar al método equivocado no hace nada, pero lo
/// dice, en vez de fallar en silencio.
enum DownloadActionResult { ok, invalidState, unknownCandidate }

/// Estados terminales (o no) de un bulk, derivados de sus pistas en el
/// momento de la consulta. Ver [DownloadsController.bulkProgress].
enum BulkOutcome {
  inProgress,
  completed,
  completedWithErrors,
  waitingForChoices,
  partiallyCompleted,
  cancelled,
}

/// Resumen agregado de un bulk. `completed` y `available` son el mismo
/// recuento (una pista del bulk ya en la pool global se considera
/// completada); se exponen ambos nombres porque `D-82` §11 pide
/// explícitamente el campo `completed` además de `available`.
class BulkDownloadProgress {
  const BulkDownloadProgress({
    required this.total,
    required this.completed,
    required this.available,
    required this.downloading,
    required this.queued,
    required this.needsPick,
    required this.failed,
    required this.cancelled,
    required this.outcome,
  });

  final int total;
  final int completed;
  final int available;
  final int downloading;
  final int queued;
  final int needsPick;
  final int failed;
  final int cancelled;
  final BulkOutcome outcome;

  @override
  String toString() =>
      'BulkDownloadProgress(total: $total, '
      'completed: $completed, downloading: $downloading, queued: $queued, '
      'needsPick: $needsPick, failed: $failed, cancelled: $cancelled, '
      'outcome: $outcome)';
}

/// Estado inmutable de las descargas del usuario actual.
class DownloadsState {
  const DownloadsState({
    required this.requests,
    required this.bulks,
    required this.cancelledTrackIdsByBulkId,
  });

  const DownloadsState.initial()
    : requests = const <DownloadRequest>[],
      bulks = const <BulkDownloadRequest>[],
      cancelledTrackIdsByBulkId = const <String, Set<String>>{};

  /// Relaciones ACTIVAS (no canceladas) del usuario con trabajos globales.
  /// La misma pista puede aparecer más de una vez si está en varios bulks
  /// solapados (`D-82` §4), o una vez con `bulkId == null` si se pidió de
  /// forma directa (no vía `Download all`).
  final List<DownloadRequest> requests;

  final List<BulkDownloadRequest> bulks;

  /// Pistas que el usuario canceló de cada bulk, indexadas por `bulkId`.
  /// No se puede derivar de [requests] (una vez cancelada, la relación
  /// desaparece de ahí): esta es la única fuente del contador `cancelled`
  /// de [DownloadsController.bulkProgress] (`D-82` §8).
  final Map<String, Set<String>> cancelledTrackIdsByBulkId;

  DownloadsState copyWith({
    List<DownloadRequest>? requests,
    List<BulkDownloadRequest>? bulks,
    Map<String, Set<String>>? cancelledTrackIdsByBulkId,
  }) {
    return DownloadsState(
      requests: requests ?? this.requests,
      bulks: bulks ?? this.bulks,
      cancelledTrackIdsByBulkId:
          cancelledTrackIdsByBulkId ?? this.cancelledTrackIdsByBulkId,
    );
  }
}

class DownloadsController extends Notifier<DownloadsState> {
  int _requestSeq = 0;
  int _bulkSeq = 0;

  /// Quien está dentro ahora mismo. Sin sesión no hay solicitante posible,
  /// y la cadena vacía no pertenece a ningún conjunto de solicitantes.
  String get _currentUserId =>
      ref.read(sessionControllerProvider).user?.id ?? '';

  @override
  DownloadsState build() {
    // Arranca el pulso de progreso simulado. En producción, un `Timer`
    // real; en tests, el override de `downloadTickSchedulerProvider` no
    // dispara nada y el test llama a `advanceSimulatedProgress` a mano.
    ref.onDispose(
      ref.read(downloadTickSchedulerProvider)(
        downloadTickInterval,
        advanceSimulatedProgress,
      ),
    );
    return DownloadsState(
      requests: ref.read(initialDownloadRequestsProvider),
      bulks: const <BulkDownloadRequest>[],
      cancelledTrackIdsByBulkId: const <String, Set<String>>{},
    );
  }

  CatalogController get _catalog =>
      ref.read(catalogControllerProvider.notifier);

  // -----------------------------------------------------------------
  // Solicitudes individuales.
  // -----------------------------------------------------------------

  /// Pide la descarga de [trackId] fuera de cualquier bulk.
  ///
  /// Regla 1 (idempotencia): si el usuario ya tiene una solicitud directa
  /// activa para [trackId], no hace nada. Si el trabajo global ya existe
  /// (por ejemplo, porque otro usuario ya lo está descargando), no se crea
  /// otro: el usuario se añade como solicitante del existente y a partir
  /// de ahí ve su progreso real.
  ///
  /// SIMULACIÓN: en memoria, nunca toca la red. El botón Download de una
  /// pista ya no llama aquí (M13); este método sigue vivo para el resto del
  /// prototipo (bulks) y sus pruebas.
  void requestDownload(String trackId) {
    final bool alreadyRequestedDirectly = state.requests.any(
      (DownloadRequest r) => r.bulkId == null && r.trackId == trackId,
    );
    if (alreadyRequestedDirectly) {
      return;
    }
    if (_catalog.globalAvailabilityOf(trackId) == Availability.available) {
      return;
    }

    _catalog.addJobRequester(trackId: trackId, userId: _currentUserId);
    _addRequest(trackId: trackId, bulkId: null);
  }

  /// Reintenta [trackId]. Solo aplica a `failed` (regla 9): sobre
  /// cualquier otro estado no hace nada y lo dice devolviendo
  /// [DownloadActionResult.invalidState] en vez de ignorarlo en silencio.
  ///
  /// SIMULACIÓN: no llama a `POST /me/downloads` con `on_failed`. Opera
  /// sobre `CatalogController` (el catálogo mock de M0), nunca sobre el
  /// catálogo real de `ServerCatalogController`; una pista fallida de
  /// verdad no pasa por aquí.
  DownloadActionResult retry(String trackId) {
    if (_catalog.globalAvailabilityOf(trackId) != Availability.failed) {
      return DownloadActionResult.invalidState;
    }

    _catalog.addJobRequester(trackId: trackId, userId: _currentUserId);
    _catalog.setJobAvailability(trackId, Availability.queued);
    _catalog.setJobProgress(trackId, null);
    _ensureDirectRequest(trackId);
    return DownloadActionResult.ok;
  }

  /// Elige [candidateId] para [trackId]. Solo aplica a `needsPick` (regla
  /// 9): sobre `failed` u otro estado no hace nada. La pista pasa a
  /// `queued`; el propio pulso de progreso la promueve a `downloading`
  /// cuando haya hueco, respetando la misma cuota de concurrencia que
  /// cualquier otra pista (regla 5).
  ///
  /// SIMULACIÓN: distinto del "Needs your pick" real de M12
  /// (`needs_pick_controller.dart`, `POST /resolutions/{id}/choice`), que
  /// es el que de verdad usa la pantalla hoy. Este método opera sobre el
  /// catálogo mock y sus propios `MatchCandidate` de juguete.
  DownloadActionResult choosePick(String trackId, String candidateId) {
    if (_catalog.globalAvailabilityOf(trackId) != Availability.needsPick) {
      return DownloadActionResult.invalidState;
    }
    final bool candidateExists = _catalog
        .candidatesOf(trackId)
        .any((MatchCandidate c) => c.id == candidateId);
    if (!candidateExists) {
      return DownloadActionResult.unknownCandidate;
    }

    _catalog.addJobRequester(trackId: trackId, userId: _currentUserId);
    _catalog.setJobAvailability(trackId, Availability.queued);
    _ensureDirectRequest(trackId);
    return DownloadActionResult.ok;
  }

  /// Cancela TODAS las relaciones activas del usuario con [trackId]
  /// (directas y de cualquier bulk). Regla 7: si quedan otros
  /// solicitantes (de otro usuario), el trabajo global sigue vivo; si no
  /// queda ninguno, se cancela y la pista vuelve a `notAvailable`. Regla
  /// 8: la pista cancelada no tiene estado propio, así que el contador de
  /// cancelaciones lo llevan los bulks afectados, no la pista.
  ///
  /// SIMULACIÓN: no llama a `POST /me/downloads/{job_id}/cancel`. Para una
  /// descarga real pedida por el botón Download, este método no tiene
  /// ningún efecto sobre el servidor -- solo sobre el catálogo mock.
  void cancelRequest(String trackId) {
    final List<DownloadRequest> toCancel = state.requests
        .where((DownloadRequest r) => r.trackId == trackId)
        .toList(growable: false);
    if (toCancel.isEmpty) {
      return;
    }

    final List<DownloadRequest> remaining = List<DownloadRequest>.of(
      state.requests,
    )..removeWhere((DownloadRequest r) => r.trackId == trackId);

    final Map<String, Set<String>> cancelledByBulk = _copyCancelledMap();
    for (final DownloadRequest request in toCancel) {
      if (request.bulkId != null) {
        cancelledByBulk
            .putIfAbsent(request.bulkId!, () => <String>{})
            .add(trackId);
      }
    }

    state = state.copyWith(
      requests: remaining,
      cancelledTrackIdsByBulkId: cancelledByBulk,
    );

    // Ninguna relación del usuario sobrevive para esta pista (se cancelaron
    // todas arriba), así que su interés global se retira sin condiciones.
    _catalog.removeJobRequester(trackId: trackId, userId: _currentUserId);
  }

  // -----------------------------------------------------------------
  // Bulks (`Download all`).
  // -----------------------------------------------------------------

  /// Crea o reutiliza el `BulkDownloadRequest` de [sourceListId] y le
  /// aplica la semántica de `D-82` §2 pista a pista, según la
  /// `Availability` YA PROYECTADA de cada [items] (la que ve este
  /// usuario):
  ///
  /// - `available`: no hace nada, no necesita relación.
  /// - `needsPick` / `failed`: se mantienen tal cual, sin crear relación
  ///   ni reintentar. Exigen una acción explícita (`choosePick`/`retry`).
  /// - `notAvailable` / `queued` / `downloading` / `matching`: se
  ///   adjuntan o crean un trabajo global (vía
  ///   `CatalogController.addJobRequester`, que ya es idempotente) y se
  ///   registra la relación de este bulk con la pista.
  ///
  /// Repetir la llamada con el mismo [sourceListId] reutiliza el mismo
  /// bulk: las pistas que ya tienen una relación activa en él no se
  /// duplican (regla 2, "downloadAll repetido es idempotente"); las que se
  /// añadieron a la lista después de la primera llamada se incorporan al
  /// final del orden relativo existente sin tocar reordenaciones previas
  /// del usuario (`reorderBulk`).
  ///
  /// SIMULACIÓN (M14): "Download all" es de lotes, y los lotes no son parte
  /// de esta pieza. Todo lo de abajo es estado en memoria.
  BulkDownloadRequest downloadAll({
    required String sourceListId,
    required String sourceListTitle,
    required List<TrackListItem> items,
  }) {
    final BulkDownloadRequest? existing = _bulkBySourceListId(sourceListId);
    final List<BulkDownloadRequest> bulks;
    final String bulkId;

    if (existing != null) {
      bulkId = existing.id;
      final List<String> order = List<String>.of(existing.orderedTrackIds);
      for (final TrackListItem item in items) {
        if (!order.contains(item.track.id)) {
          order.add(item.track.id);
        }
      }
      bulks = List<BulkDownloadRequest>.of(state.bulks);
      bulks[bulks.indexWhere((BulkDownloadRequest b) => b.id == bulkId)] =
          existing.copyWith(orderedTrackIds: order);
    } else {
      bulkId = 'bulk-${_bulkSeq++}';
      bulks = List<BulkDownloadRequest>.of(state.bulks)
        ..add(
          BulkDownloadRequest(
            id: bulkId,
            sourceListId: sourceListId,
            sourceListTitle: sourceListTitle,
            orderedTrackIds: _dedupedTrackIdsOf(items),
            createdAt: MockClock.now,
          ),
        );
    }

    final List<DownloadRequest> requests = List<DownloadRequest>.of(
      state.requests,
    );
    final Map<String, Set<String>> cancelledByBulk = _copyCancelledMap();

    for (final TrackListItem item in items) {
      final String trackId = item.track.id;
      switch (item.availability) {
        case Availability.available:
        case Availability.needsPick:
        case Availability.failed:
          // Regla 2: se mantienen visibles tal cual, sin crear relación ni
          // reintentar. `available` no necesita nada; `needsPick`/`failed`
          // exigen una acción explícita del usuario.
          break;
        case Availability.notAvailable:
        case Availability.queued:
        case Availability.downloading:
        case Availability.matching:
          final bool alreadyInThisBulk = requests.any(
            (DownloadRequest r) => r.bulkId == bulkId && r.trackId == trackId,
          );
          if (alreadyInThisBulk) {
            break;
          }
          _catalog.addJobRequester(trackId: trackId, userId: _currentUserId);
          requests.add(
            DownloadRequest(
              id: 'request-${_requestSeq++}',
              trackId: trackId,
              requestedByUserId: _currentUserId,
              requestedAt: MockClock.now,
              bulkId: bulkId,
            ),
          );
          // Si esta pista había sido cancelada de este mismo bulk y el
          // usuario vuelve a pedir el bulk entero, deja de contar como
          // cancelada: ahora vuelve a tener una relación activa.
          cancelledByBulk[bulkId]?.remove(trackId);
      }
    }

    state = state.copyWith(
      bulks: bulks,
      requests: requests,
      cancelledTrackIdsByBulkId: cancelledByBulk,
    );
    return bulks.firstWhere((BulkDownloadRequest b) => b.id == bulkId);
  }

  /// Cambia el orden relativo **de este bulk** (regla 3): NO es la cola
  /// global de descarga del servidor, que puede intercalar solicitudes de
  /// otros usuarios y otros bulks; es solo la prioridad relativa que este
  /// usuario le da a las pistas de esta lista.
  ///
  /// SIMULACIÓN (M14): reordenar es de lotes. Estado en memoria.
  void reorderBulk(String bulkId, int oldIndex, int newIndex) {
    final int bulkIndex = state.bulks.indexWhere(
      (BulkDownloadRequest b) => b.id == bulkId,
    );
    if (bulkIndex == -1) {
      return;
    }
    final BulkDownloadRequest bulk = state.bulks[bulkIndex];
    if (oldIndex < 0 ||
        oldIndex >= bulk.orderedTrackIds.length ||
        newIndex < 0 ||
        newIndex >= bulk.orderedTrackIds.length) {
      return;
    }

    final List<String> order = List<String>.of(bulk.orderedTrackIds);
    final String moved = order.removeAt(oldIndex);
    order.insert(newIndex, moved);

    final List<BulkDownloadRequest> bulks = List<BulkDownloadRequest>.of(
      state.bulks,
    );
    bulks[bulkIndex] = bulk.copyWith(orderedTrackIds: order);
    state = state.copyWith(bulks: bulks);
  }

  /// Cancela las relaciones DE ESTE USUARIO con [bulkId]. Regla 6: no
  /// destruye el trabajo global compartido (si quedan otros solicitantes,
  /// la descarga sigue), y si el usuario sigue queriendo alguna de esas
  /// pistas desde OTRO bulk activo (o de forma directa), esa relación no
  /// se toca: solo desaparece la relación del bulk cancelado.
  // SIMULACIÓN (M14): cancelar un bulk es de lotes. Estado en memoria.
  void cancelBulk(String bulkId) {
    final List<DownloadRequest> toCancel = state.requests
        .where((DownloadRequest r) => r.bulkId == bulkId)
        .toList(growable: false);
    if (toCancel.isEmpty) {
      return;
    }

    final List<DownloadRequest> remaining = List<DownloadRequest>.of(
      state.requests,
    )..removeWhere((DownloadRequest r) => r.bulkId == bulkId);

    final Map<String, Set<String>> cancelledByBulk = _copyCancelledMap();
    cancelledByBulk
        .putIfAbsent(bulkId, () => <String>{})
        .addAll(toCancel.map((DownloadRequest r) => r.trackId));

    state = state.copyWith(
      requests: remaining,
      cancelledTrackIdsByBulkId: cancelledByBulk,
    );

    // Por cada pista tocada, el interés global del usuario solo se retira
    // si no le queda NINGUNA otra relación activa (de otro bulk o
    // directa) con esa misma pista.
    final Set<String> touchedTrackIds = toCancel
        .map((DownloadRequest r) => r.trackId)
        .toSet();
    for (final String trackId in touchedTrackIds) {
      final bool stillWanted = remaining.any(
        (DownloadRequest r) => r.trackId == trackId,
      );
      if (!stillWanted) {
        _catalog.removeJobRequester(trackId: trackId, userId: _currentUserId);
      }
    }
  }

  /// Prioridad efectiva de [trackId]: la mejor (más baja) posición
  /// relativa entre todos los bulks activos del usuario que todavía
  /// tienen una relación viva para esta pista (regla 4). "Más baja" gana
  /// porque el orden relativo de un bulk numera de mejor a peor posición
  /// empezando en 0. Se deriva como un MÍNIMO, nunca sobrescribiendo una
  /// prioridad con otra: si la pista sale de un bulk, la prioridad cae de
  /// forma natural a la del resto de bulks que todavía la contienen.
  /// Devuelve `null` si la pista solo tiene una solicitud directa (sin
  /// bulk) o ninguna relación activa.
  int? effectivePriority(String trackId) {
    int? best;
    for (final DownloadRequest request in state.requests) {
      if (request.trackId != trackId || request.bulkId == null) {
        continue;
      }
      final BulkDownloadRequest? bulk = _bulkById(request.bulkId!);
      if (bulk == null) {
        continue;
      }
      final int position = bulk.orderedTrackIds.indexOf(trackId);
      if (position < 0) {
        continue;
      }
      if (best == null || position < best) {
        best = position;
      }
    }
    return best;
  }

  /// Resumen agregado de [bulkId] (regla 11). `needsPick` y `failed` no
  /// bloquean al resto: cada pista se cuenta por su propio estado actual,
  /// independiente de las demás.
  BulkDownloadProgress bulkProgress(String bulkId) {
    final BulkDownloadRequest? bulk = _bulkById(bulkId);
    if (bulk == null) {
      return const BulkDownloadProgress(
        total: 0,
        completed: 0,
        available: 0,
        downloading: 0,
        queued: 0,
        needsPick: 0,
        failed: 0,
        cancelled: 0,
        outcome: BulkOutcome.cancelled,
      );
    }

    final Set<String> cancelledTrackIds =
        state.cancelledTrackIdsByBulkId[bulkId] ?? const <String>{};

    int available = 0;
    int downloading = 0;
    int queued = 0;
    int needsPick = 0;
    int failed = 0;
    int cancelled = 0;

    for (final String trackId in bulk.orderedTrackIds) {
      if (cancelledTrackIds.contains(trackId)) {
        cancelled++;
        continue;
      }
      switch (_catalog.globalAvailabilityOf(trackId)) {
        case Availability.available:
          available++;
        case Availability.downloading:
        case Availability.matching:
          downloading++;
        case Availability.queued:
          queued++;
        case Availability.needsPick:
          needsPick++;
        case Availability.failed:
          failed++;
        case Availability.notAvailable:
          // No debería ocurrir: la regla 2 siempre deja cada pista en un
          // trabajo activo o la excluye explícitamente. Si ocurriera, no
          // se cuenta en ningún cubo para no falsear el resumen.
          break;
      }
    }

    final int total = bulk.orderedTrackIds.length;
    return BulkDownloadProgress(
      total: total,
      completed: available,
      available: available,
      downloading: downloading,
      queued: queued,
      needsPick: needsPick,
      failed: failed,
      cancelled: cancelled,
      outcome: _outcomeFor(
        total: total,
        available: available,
        downloading: downloading,
        queued: queued,
        needsPick: needsPick,
        failed: failed,
        cancelled: cancelled,
      ),
    );
  }

  // -----------------------------------------------------------------
  // Progreso simulado (regla de `Progreso simulado` de `D-82`).
  //
  // SIMULACIÓN (M16): `percent`/`bytesPerSecond`/`etaSeconds` reales llegan
  // `null` siempre en M13 (`D-37`, ningún worker escribe deltas todavía), y
  // este bloque entero es el relleno de mientras tanto -- un timer que
  // inventa avance determinista para que la pantalla de M0 no se vea vacía.
  // Ninguna de sus pistas corresponde a una descarga real del servidor.
  // -----------------------------------------------------------------

  /// Avanza un tick del progreso simulado: primero hace avanzar las
  /// pistas que ya están `downloading`, y con el hueco que quede libre,
  /// promueve pistas `queued` a `downloading` repartiendo entre bulks por
  /// turnos (regla 12: dos bulks activos avanzan los dos, un bulk de 500
  /// no monopoliza el avance).
  void advanceSimulatedProgress() {
    _advanceDownloadingTracks();
    _promoteQueuedTracks();
  }

  Set<String> _trackedTrackIds() =>
      state.requests.map((DownloadRequest r) => r.trackId).toSet();

  void _advanceDownloadingTracks() {
    for (final String trackId in _trackedTrackIds()) {
      if (_catalog.globalAvailabilityOf(trackId) != Availability.downloading) {
        continue;
      }
      final DownloadProgress? current = _catalog.progressOf(trackId);
      final double nextPercent =
          ((current?.percent ?? 0) + _progressStepPerTick).clamp(0.0, 1.0);

      if (nextPercent >= 1.0) {
        _catalog.completeJob(trackId);
        continue;
      }

      final int totalBytes = current?.totalBytes ?? _simulatedTotalBytes;
      final int downloadedBytes = (totalBytes * nextPercent).round();
      final int remainingBytes = totalBytes - downloadedBytes;
      _catalog.setJobProgress(
        trackId,
        DownloadProgress(
          percent: nextPercent,
          downloadedBytes: downloadedBytes,
          totalBytes: totalBytes,
          bytesPerSecond: _simulatedBytesPerSecond,
          etaSeconds: (remainingBytes / _simulatedBytesPerSecond).round(),
        ),
      );
    }
  }

  void _promoteQueuedTracks() {
    final Set<String> tracked = _trackedTrackIds();
    final int downloadingCount = tracked
        .where(
          (String id) =>
              _catalog.globalAvailabilityOf(id) == Availability.downloading,
        )
        .length;
    int freeSlots = maxConcurrentActiveDownloads - downloadingCount;
    if (freeSlots <= 0) {
      return;
    }

    final List<String> queuedTracked = tracked
        .where(
          (String id) =>
              _catalog.globalAvailabilityOf(id) == Availability.queued,
        )
        .toList(growable: false);
    if (queuedTracked.isEmpty) {
      return;
    }

    for (final String trackId in _fairOrder(queuedTracked)) {
      if (freeSlots <= 0) {
        break;
      }
      _catalog.setJobAvailability(trackId, Availability.downloading);
      _catalog.setJobProgress(
        trackId,
        const DownloadProgress(
          percent: 0,
          downloadedBytes: 0,
          totalBytes: _simulatedTotalBytes,
          bytesPerSecond: _simulatedBytesPerSecond,
        ),
      );
      freeSlots--;
    }
  }

  /// Reparte [trackIds] por turnos entre los bulks (o la solicitud
  /// directa) que los trajeron, en vez de agotar uno antes de tocar el
  /// siguiente (regla 12, equidad). Cada pista se agrupa por el bulk de
  /// creación más antigua que todavía tiene una relación activa con ella
  /// (o `'direct'` si solo tiene una solicitud directa); dentro de cada
  /// grupo se conserva el orden relativo de ese bulk (regla 3).
  List<String> _fairOrder(List<String> trackIds) {
    final List<String> bucketOrder = <String>[];
    final Map<String, List<String>> byBucket = <String, List<String>>{};

    for (final String trackId in trackIds) {
      final String bucketKey = _primaryBucketFor(trackId);
      final List<String> bucket = byBucket.putIfAbsent(bucketKey, () {
        bucketOrder.add(bucketKey);
        return <String>[];
      });
      bucket.add(trackId);
    }

    for (final String bucketKey in byBucket.keys) {
      if (bucketKey == 'direct') {
        continue; // Ya están en orden de solicitud (orden de aparición).
      }
      final BulkDownloadRequest bulk = _bulkById(bucketKey)!;
      byBucket[bucketKey]!.sort(
        (String a, String b) => bulk.orderedTrackIds
            .indexOf(a)
            .compareTo(bulk.orderedTrackIds.indexOf(b)),
      );
    }

    final List<String> result = <String>[];
    final Map<String, int> cursorByBucket = <String, int>{
      for (final String key in byBucket.keys) key: 0,
    };
    int bucketCursor = 0;
    while (result.length < trackIds.length) {
      final String bucketKey = bucketOrder[bucketCursor % bucketOrder.length];
      final int cursor = cursorByBucket[bucketKey]!;
      final List<String> bucket = byBucket[bucketKey]!;
      if (cursor < bucket.length) {
        result.add(bucket[cursor]);
        cursorByBucket[bucketKey] = cursor + 1;
      }
      bucketCursor++;
    }
    return result;
  }

  String _primaryBucketFor(String trackId) {
    for (final BulkDownloadRequest bulk in state.bulks) {
      final bool hasActiveRelation = state.requests.any(
        (DownloadRequest r) => r.bulkId == bulk.id && r.trackId == trackId,
      );
      if (hasActiveRelation) {
        return bulk.id;
      }
    }
    return 'direct';
  }

  BulkOutcome _outcomeFor({
    required int total,
    required int available,
    required int downloading,
    required int queued,
    required int needsPick,
    required int failed,
    required int cancelled,
  }) {
    if (total == 0 || available == total) {
      return BulkOutcome.completed;
    }
    if (downloading > 0 || queued > 0) {
      return BulkOutcome.inProgress;
    }
    if (cancelled == total) {
      return BulkOutcome.cancelled;
    }
    if (needsPick > 0 && failed == 0) {
      return BulkOutcome.waitingForChoices;
    }
    if (failed > 0) {
      return BulkOutcome.completedWithErrors;
    }
    // Combinación de disponibles/cancelados sin fallos ni pendientes de
    // elegir: el usuario canceló parte y el resto ya está disponible.
    return BulkOutcome.partiallyCompleted;
  }

  // -----------------------------------------------------------------
  // Helpers de lectura para la UI y los tests.
  // -----------------------------------------------------------------

  List<DownloadRequest> requestsForTrack(String trackId) => state.requests
      .where((DownloadRequest r) => r.trackId == trackId)
      .toList(growable: false);

  BulkDownloadRequest? bulkById(String bulkId) => _bulkById(bulkId);

  BulkDownloadRequest? _bulkById(String bulkId) {
    for (final BulkDownloadRequest bulk in state.bulks) {
      if (bulk.id == bulkId) {
        return bulk;
      }
    }
    return null;
  }

  BulkDownloadRequest? _bulkBySourceListId(String sourceListId) {
    for (final BulkDownloadRequest bulk in state.bulks) {
      if (bulk.sourceListId == sourceListId) {
        return bulk;
      }
    }
    return null;
  }

  void _addRequest({required String trackId, required String? bulkId}) {
    final List<DownloadRequest> requests =
        List<DownloadRequest>.of(state.requests)..add(
          DownloadRequest(
            id: 'request-${_requestSeq++}',
            trackId: trackId,
            requestedByUserId: _currentUserId,
            requestedAt: MockClock.now,
            bulkId: bulkId,
          ),
        );
    state = state.copyWith(requests: requests);
  }

  /// Asegura que exista una solicitud directa (sin bulk) para [trackId].
  /// La usan `retry`/`choosePick`: no sabemos a qué bulk pertenecía una
  /// pista `failed`/`needsPick` porque `downloadAll` no crea relación para
  /// ellas (regla 2), así que la relación que nace aquí es siempre
  /// directa.
  void _ensureDirectRequest(String trackId) {
    final bool alreadyDirect = state.requests.any(
      (DownloadRequest r) => r.bulkId == null && r.trackId == trackId,
    );
    if (!alreadyDirect) {
      _addRequest(trackId: trackId, bulkId: null);
    }
  }

  Map<String, Set<String>> _copyCancelledMap() => <String, Set<String>>{
    for (final MapEntry<String, Set<String>> entry
        in state.cancelledTrackIdsByBulkId.entries)
      entry.key: Set<String>.of(entry.value),
  };
}

/// Ids de pista de [items] sin duplicados, en su primer orden de
/// aparición.
List<String> _dedupedTrackIdsOf(List<TrackListItem> items) {
  final List<String> ids = <String>[];
  for (final TrackListItem item in items) {
    if (!ids.contains(item.track.id)) {
      ids.add(item.track.id);
    }
  }
  return ids;
}

final NotifierProvider<DownloadsController, DownloadsState>
downloadsControllerProvider =
    NotifierProvider<DownloadsController, DownloadsState>(
      DownloadsController.new,
    );
