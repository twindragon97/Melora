/// Capa optimista de «Pause all / Resume all» (M15 U2, D-241, guía de feedback
/// R2 y R9).
///
/// Es una capa **encima** del almacén, no una escritura en él. Por eso no choca
/// con los suelos de M19: una lectura vieja que llegue mientras la petición
/// vuela entra o no en el almacén según su suelo, pero la capa tapa el botón y
/// las filas hasta que el servidor responde, y no hay nada que revertir en el
/// almacén si falla.
///
/// Dos tiempos (R9):
/// - al pulsar ([begin]): el botón y las filas cambian al instante;
/// - al responder el servidor ([settle]): el botón pasa a leer el almacén (que
///   la respuesta ya actualizó), y las filas siguen en su estado de espera hasta
///   que llegue el estado real (el siguiente cambio estructural del almacén) o
///   venza [pauseOptimismTimeout].
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import 'download_sync_store.dart';
import 'rotation_optimism.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Tope de la espera tras la respuesta: pasado este tiempo la capa se quita
/// aunque no haya llegado ningún cambio, para que nunca se quede pegada (el
/// límite de 10 s tras el que se pierde la atención, NN/g).
const Duration pauseOptimismTimeout = Duration(seconds: 10);

class PauseOptimism {
  const PauseOptimism({required this.pausedByYou, this.settledRevision});

  /// A lo que el usuario quiso llevar `paused_by_you`.
  final bool pausedByYou;

  /// `structuralRevision` del almacén justo después de aplicar la respuesta;
  /// `null` mientras la petición vuela.
  final int? settledRevision;

  bool get isSettled => settledRevision != null;
}

class PauseAllOptimismController extends Notifier<PauseOptimism?> {
  /// Invalida el temporizador de una capa anterior.
  int _generation = 0;

  @override
  PauseOptimism? build() {
    // La capa es del usuario que pulsó.
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    ref.listen(
      downloadSyncStoreProvider.select(
        (DownloadSyncState s) => s.structuralRevision,
      ),
      (int? _, int revision) {
        final PauseOptimism? current = state;
        if (current != null &&
            current.isSettled &&
            revision != current.settledRevision) {
          clear();
        }
      },
    );
    _generation++;
    return null;
  }

  void begin({required bool pausedByYou}) {
    _generation++;
    state = PauseOptimism(pausedByYou: pausedByYou);
  }

  /// Llamar **después** de aplicar la respuesta al almacén.
  void settle() {
    final PauseOptimism? current = state;
    if (current == null) {
      return;
    }
    final int revision = ref.read(downloadSyncStoreProvider).structuralRevision;
    state = PauseOptimism(
      pausedByYou: current.pausedByYou,
      settledRevision: revision,
    );
    final int generation = ++_generation;
    ref.read(toastSchedulerProvider)(pauseOptimismTimeout, () {
      if (generation == _generation) {
        clear();
      }
    });
  }

  void clear() {
    _generation++;
    state = null;
  }
}

final NotifierProvider<PauseAllOptimismController, PauseOptimism?>
pauseAllOptimismProvider =
    NotifierProvider<PauseAllOptimismController, PauseOptimism?>(
      PauseAllOptimismController.new,
    );

/// Lo que dice el botón: mientras la petición vuela, lo que el usuario pidió;
/// después, el almacén. `null` si el servidor no manda `paused_by_you`.
final Provider<bool?> displayedPausedByYouProvider = Provider<bool?>((Ref ref) {
  final PauseOptimism? optimism = ref.watch(pauseAllOptimismProvider);
  final bool? stored = ref.watch(
    downloadSyncStoreProvider.select((DownloadSyncState s) => s.pausedByYou),
  );
  if (stored == null) {
    return null;
  }
  return optimism != null && !optimism.isSettled
      ? optimism.pausedByYou
      : stored;
});

/// Las filas del almacén con las capas puestas (Pause all y rotar, U3b).
/// Reanudar: las «Paused by you» pasan
/// a [DownloadQueueWait.waitingToStart]. Pausar: las que esperan en cola pasan a
/// «Paused by you». El resto no se toca.
final Provider<List<DownloadListRow>> displayedDownloadRowsProvider =
    Provider<List<DownloadListRow>>((Ref ref) {
      final PauseOptimism? optimism = ref.watch(pauseAllOptimismProvider);
      final RotationOptimism? rotation = ref.watch(rotationOptimismProvider);
      final List<DownloadListRow> stored = ref
          .watch(
            downloadSyncStoreProvider.select((DownloadSyncState s) => s.rows),
          )
          .values
          .toList(growable: false);
      final List<DownloadListRow> rows = optimism == null
          ? stored
          : <DownloadListRow>[
              for (final DownloadListRow row in stored)
                if (optimism.pausedByYou &&
                    row.rowState == DownloadRowState.queued &&
                    row.queueWait != DownloadQueueWait.pausedByAdmin)
                  row.withQueueWait(DownloadQueueWait.pausedByYou)
                else if (!optimism.pausedByYou &&
                    row.queueWait == DownloadQueueWait.pausedByYou)
                  row.withQueueWait(DownloadQueueWait.waitingToStart)
                else
                  row,
            ];
      return rotation == null ? rows : applyRotation(rows, rotation.rowKey);
    });
