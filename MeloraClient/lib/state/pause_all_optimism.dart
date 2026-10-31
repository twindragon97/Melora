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
///   la respuesta ya actualizó), y cada fila afectada sigue en su estado de
///   espera hasta que llegue **su** estado real (un upsert de esa fila) o venza
///   [pauseOptimismTimeout], que relee en vez de soltar a ciegas. Un cambio de
///   otra fila no la suelta.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../ui/strings/app_strings.dart';
import 'download_sync_store.dart';
import 'optimism_scheduler.dart';
import 'rotation_optimism.dart';
import 'server_downloads_controller.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Tope de la espera tras la respuesta: pasado este tiempo la capa se quita
/// aunque no haya llegado ningún cambio, para que nunca se quede pegada (el
/// límite de 10 s tras el que se pierde la atención, NN/g).
const Duration pauseOptimismTimeout = Duration(seconds: 10);

class PauseOptimism {
  const PauseOptimism({
    required this.pausedByYou,
    required this.rowKeys,
    this.settledRows,
  });

  /// A lo que el usuario quiso llevar `paused_by_you`.
  final bool pausedByYou;

  /// Claves de las filas que la capa cambia: las que el pulsar afectaba en el
  /// almacén en ese momento. Una fila que llega después no se toca.
  final Set<String> rowKeys;

  /// Las filas del almacén, tal como estaban justo después de aplicar la
  /// respuesta; `null` mientras la petición vuela. Una clave sale de la capa
  /// cuando su fila deja de ser ésta (llegó su estado real) o desaparece.
  final Map<String, DownloadListRow>? settledRows;

  bool get isSettled => settledRows != null;
}

/// Lo que la capa pone en [row] al llevar `paused_by_you` a [pausedByYou], o
/// `null` si no la afecta.
DownloadQueueWait? _optimisticWait(DownloadListRow row, bool pausedByYou) {
  if (pausedByYou &&
      row.rowState == DownloadRowState.queued &&
      row.queueWait != DownloadQueueWait.pausedByAdmin) {
    return DownloadQueueWait.pausedByYou;
  }
  if (!pausedByYou && row.queueWait == DownloadQueueWait.pausedByYou) {
    return DownloadQueueWait.waitingToStart;
  }
  return null;
}

DownloadListRow _withOptimisticWait(DownloadListRow row, bool pausedByYou) {
  final DownloadQueueWait? wait = _optimisticWait(row, pausedByYou);
  return wait == null ? row : row.withQueueWait(wait);
}

class PauseAllOptimismController extends Notifier<PauseOptimism?> {
  /// Invalida el temporizador de una capa anterior.
  int _generation = 0;

  @override
  PauseOptimism? build() {
    // Al invalidar, no al reconstruir: Riverpod reconstruye en perezoso y un
    // plazo en vuelo no pasaría por `build`.
    ref.onDispose(() => _generation++);
    // La capa es del usuario que pulsó.
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    ref.listen(
      downloadSyncStoreProvider.select((DownloadSyncState s) => s.rows),
      (_, Map<String, DownloadListRow> rows) {
        final Map<String, DownloadListRow>? settled = state?.settledRows;
        if (settled == null) {
          return;
        }
        // Identidad: un upsert de la fila la sustituye por otro objeto; el resto
        // de cambios del almacén (filas ajenas) la dejan como estaba.
        final Map<String, DownloadListRow>
        remaining = <String, DownloadListRow>{
          for (final MapEntry<String, DownloadListRow> entry in settled.entries)
            if (identical(rows[entry.key], entry.value)) entry.key: entry.value,
        };
        if (remaining.length == settled.length) {
          return;
        }
        if (remaining.isEmpty) {
          clear();
          return;
        }
        state = PauseOptimism(
          pausedByYou: state!.pausedByYou,
          rowKeys: remaining.keys.toSet(),
          settledRows: remaining,
        );
      },
    );
    return null;
  }

  void begin({required bool pausedByYou}) {
    _generation++;
    final Map<String, DownloadListRow> stored = ref
        .read(downloadSyncStoreProvider)
        .rows;
    state = PauseOptimism(
      pausedByYou: pausedByYou,
      rowKeys: <String>{
        for (final DownloadListRow row in stored.values)
          if (_optimisticWait(row, pausedByYou) != null) row.key,
      },
    );
  }

  /// Llamar **después** de aplicar la respuesta al almacén.
  void settle() {
    final PauseOptimism? current = state;
    if (current == null) {
      return;
    }
    final Map<String, DownloadListRow> stored = ref
        .read(downloadSyncStoreProvider)
        .rows;
    final Map<String, DownloadListRow> settledRows = <String, DownloadListRow>{
      for (final String key in current.rowKeys)
        if (stored[key] case final DownloadListRow row) key: row,
    };
    if (settledRows.isEmpty) {
      // El botón ya lee el almacén y no queda ninguna fila que sostener.
      clear();
      return;
    }
    state = PauseOptimism(
      pausedByYou: current.pausedByYou,
      rowKeys: settledRows.keys.toSet(),
      settledRows: settledRows,
    );
    final int generation = ++_generation;
    _scheduleExpiry(generation, isRetry: false);
  }

  void _scheduleExpiry(int generation, {required bool isRetry}) {
    ref.read(optimismSchedulerProvider)(pauseOptimismTimeout, () {
      unawaited(_expire(generation, isRetry: isRetry));
    });
  }

  /// Vence el plazo sin que llegara el estado real. La respuesta de pausar no
  /// trae filas y el canal puede no entregar nada, así que soltar la capa a
  /// ciegas devolvería en silencio una acción que sí salió bien: se relee y se
  /// suelta cuando llega una lectura. Si la espera era de una lectura anterior
  /// a la acción, el almacén la descarta y no cambia nada: se da otro plazo una
  /// sola vez y, si tampoco llega ninguna, se suelta avisando.
  Future<void> _expire(int generation, {required bool isRetry}) async {
    if (!ref.mounted) {
      return;
    }
    // Leer `state` fuerza la reconstrucción tras un cambio de usuario y da el
    // `null`; la generación ya la subió `onDispose`.
    final PauseOptimism? current = state;
    if (current == null || generation != _generation) {
      return;
    }
    final ServerDownloadsController downloads = ref.read(
      serverDownloadsProvider.notifier,
    );
    final int landedBefore = downloads.readsLanded;
    await downloads.refreshUnlessReading();
    if (generation != _generation || !ref.mounted) {
      return;
    }
    final bool hasLanded = downloads.readsLanded != landedBefore;
    if (!hasLanded && !isRetry) {
      _scheduleExpiry(++_generation, isRetry: true);
      return;
    }
    final bool rereadFailed =
        !hasLanded || ref.read(serverDownloadsProvider).hasError;
    clear();
    if (rereadFailed) {
      ref
          .read(toastControllerProvider.notifier)
          .show(AppStrings.downloadRequestFailed);
    }
  }

  void clear() {
    if (!ref.mounted) {
      return;
    }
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
      final List<RotationEntry> rotations = ref.watch(rotationOptimismProvider);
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
                if (optimism.rowKeys.contains(row.key))
                  _withOptimisticWait(row, optimism.pausedByYou)
                else
                  row,
            ];
      return applyRotations(rows, rotations);
    });
