/// Capa optimista de «tocar una fila en cola de Downloads» (M15 U3b, D-240,
/// guia de feedback R2, R3 y R8).
///
/// Mismas reglas que la de Pause all (`pause_all_optimism.dart`): es una capa
/// encima del almacen, no una escritura en el; se pone al pulsar ([begin]), se
/// asienta con la respuesta ([settle]) y se quita ([clear]) al fallar, con el
/// siguiente cambio estructural del almacen (llega el orden real), al cambiar de
/// usuario o al vencer [rotationOptimismTimeout]. Una lectura vieja no la pisa
/// porque la capa se aplica sobre las filas que haya en el almacen, por clave.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import 'download_sync_store.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Tope de la espera tras la respuesta (igual que Pause all).
const Duration rotationOptimismTimeout = Duration(seconds: 10);

class RotationOptimism {
  const RotationOptimism({required this.rowKey, this.settledRevision});

  /// `DownloadListRow.key` de la fila tocada.
  final String rowKey;

  /// `structuralRevision` justo despues de aplicar la respuesta; `null` mientras
  /// la peticion vuela.
  final int? settledRevision;

  bool get isSettled => settledRevision != null;
}

class RotationOptimismController extends Notifier<RotationOptimism?> {
  /// Invalida el temporizador de una capa anterior.
  int _generation = 0;

  @override
  RotationOptimism? build() {
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    ref.listen(
      downloadSyncStoreProvider.select(
        (DownloadSyncState s) => s.structuralRevision,
      ),
      (int? _, int revision) {
        final RotationOptimism? current = state;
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

  void begin(String rowKey) {
    _generation++;
    state = RotationOptimism(rowKey: rowKey);
  }

  /// Llamar **despues** de aplicar la respuesta al almacen.
  void settle() {
    final RotationOptimism? current = state;
    if (current == null) {
      return;
    }
    state = RotationOptimism(
      rowKey: current.rowKey,
      settledRevision: ref.read(downloadSyncStoreProvider).structuralRevision,
    );
    final int generation = ++_generation;
    ref.read(toastSchedulerProvider)(rotationOptimismTimeout, () {
      if (generation == _generation && ref.mounted) {
        clear();
      }
    });
  }

  void clear() {
    if (!ref.mounted) {
      return;
    }
    _generation++;
    state = null;
  }
}

final NotifierProvider<RotationOptimismController, RotationOptimism?>
rotationOptimismProvider =
    NotifierProvider<RotationOptimismController, RotationOptimism?>(
      RotationOptimismController.new,
    );

/// Reproduce en [rows] lo que hace el servidor al rotar [rowKey] (ADR-0028
/// §5.1): la fila tocada pasa al frente de la `Q` de su lote y las que iban
/// delante van al final, cada grupo en su orden. Las filas de otros lotes, las
/// sueltas y las «Paused by you» no se mueven. Los `#n` de los huecos se
/// conservan: cada hueco guarda su numero y lo lleva la fila que lo ocupa.
///
/// El lote es `bulkId` de la fila; si no lo trae (fila con job) se toman todas
/// las rotables sin lote, que es una aproximacion: el servidor elige el lote por
/// el rango de la fila (ADR-0028 §5.1) y el cliente no lo sabe.
List<DownloadListRow> applyRotation(List<DownloadListRow> rows, String rowKey) {
  final int tappedIndex = rows.indexWhere(
    (DownloadListRow r) => r.key == rowKey,
  );
  if (tappedIndex < 0) {
    return rows;
  }
  final DownloadListRow tapped = rows[tappedIndex];
  bool inBatch(DownloadListRow r) =>
      r.rowState == DownloadRowState.queued &&
      r.queueWait != DownloadQueueWait.pausedByYou &&
      (r.reprioritizable ?? false) &&
      r.bulkId == tapped.bulkId;
  if (!inBatch(tapped)) {
    return rows;
  }
  final List<int> slots = <int>[
    for (int i = 0; i < rows.length; i++)
      if (inBatch(rows[i])) i,
  ];
  if (slots.first == tappedIndex) {
    return rows;
  }
  final List<DownloadListRow> reordered = <DownloadListRow>[
    tapped,
    for (final int i in slots)
      if (i > tappedIndex) rows[i],
    for (final int i in slots)
      if (i < tappedIndex) rows[i],
  ];
  final List<DownloadListRow> result = List<DownloadListRow>.of(rows);
  for (int n = 0; n < slots.length; n++) {
    result[slots[n]] = reordered[n].withQueuePosition(
      rows[slots[n]].queuePosition,
    );
  }
  return result;
}
