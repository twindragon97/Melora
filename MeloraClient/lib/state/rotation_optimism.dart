/// Capa optimista de «tocar una fila en cola de Downloads» (M15 U3b, D-240,
/// guia de feedback R2, R3 y R8).
///
/// Mismas reglas que la de Pause all (`pause_all_optimism.dart`): es una capa
/// encima del almacen, no una escritura en el. Cada rotacion es una entrada con
/// su propio token, en orden de pulsacion: [RotationOptimismController.begin] la
/// pone, `settle` la asienta con la respuesta y `clear` la quita al fallar, y
/// ninguna de las dos toca a las demas. Asentada, la entrada sostiene las filas
/// de su lote tal como estaban en el almacen y se va cuando **una de ellas**
/// cambia (llego el orden real: un upsert o un snapshot), cuando cambia el
/// usuario o cuando vence [rotationOptimismTimeout], que relee en vez de soltar a
/// ciegas. Un cambio ajeno al lote no la suelta.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../ui/strings/app_strings.dart';
import 'download_sync_store.dart';
import 'optimism_scheduler.dart';
import 'server_downloads_controller.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Tope de la espera tras la respuesta (igual que Pause all).
const Duration rotationOptimismTimeout = Duration(seconds: 10);

class RotationEntry {
  const RotationEntry({
    required this.token,
    required this.rowKey,
    required this.batchKeys,
    this.settledRows,
  });

  /// Identifica esta rotacion: `settle` y `clear` solo tocan la suya.
  final int token;

  /// `DownloadListRow.key` de la fila tocada.
  final String rowKey;

  /// Claves de las filas del lote de la tocada al pulsar.
  final Set<String> batchKeys;

  /// Las filas del lote tal como estaban justo despues de aplicar la respuesta;
  /// `null` mientras la peticion vuela. La entrada sale cuando alguna deja de
  /// ser esta (llego el orden real) o desaparece.
  final Map<String, DownloadListRow>? settledRows;

  bool get isSettled => settledRows != null;
}

/// Las rotaciones en curso, en el orden en que se pulsaron.
class RotationOptimismController extends Notifier<List<RotationEntry>> {
  int _lastToken = 0;

  @override
  List<RotationEntry> build() {
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    ref.listen(
      downloadSyncStoreProvider.select((DownloadSyncState s) => s.rows),
      (_, Map<String, DownloadListRow> rows) {
        final List<RotationEntry> kept = <RotationEntry>[
          for (final RotationEntry entry in state)
            if (!_hasBatchChanged(entry, rows)) entry,
        ];
        if (kept.length != state.length) {
          state = kept;
        }
      },
    );
    return const <RotationEntry>[];
  }

  /// Identidad: un upsert de la fila la sustituye por otro objeto; los cambios
  /// de filas de otros lotes la dejan como estaba.
  bool _hasBatchChanged(
    RotationEntry entry,
    Map<String, DownloadListRow> rows,
  ) {
    final Map<String, DownloadListRow>? settled = entry.settledRows;
    return settled != null &&
        settled.entries.any(
          (MapEntry<String, DownloadListRow> e) =>
              !identical(rows[e.key], e.value),
        );
  }

  /// Pone la capa y devuelve el token de esta rotacion. Una fila sin lote
  /// (servidor anterior a V0) no se reordena: no hay entrada y `settle` y `clear`
  /// con su token no hacen nada.
  int begin(String rowKey) {
    final int token = ++_lastToken;
    final Map<String, DownloadListRow> stored = ref
        .read(downloadSyncStoreProvider)
        .rows;
    final DownloadListRow? tapped = stored[rowKey];
    if (tapped == null || tapped.bulkId == null || !_isRotatable(tapped)) {
      return token;
    }
    state = <RotationEntry>[
      ...state,
      RotationEntry(
        token: token,
        rowKey: rowKey,
        batchKeys: <String>{
          for (final DownloadListRow row in stored.values)
            if (_isInBatch(row, tapped.bulkId)) row.key,
        },
      ),
    ];
    return token;
  }

  /// Llamar **despues** de aplicar la respuesta al almacen.
  void settle(int token) {
    final RotationEntry? entry = _entryOf(token);
    if (entry == null || !ref.mounted) {
      return;
    }
    final Map<String, DownloadListRow> stored = ref
        .read(downloadSyncStoreProvider)
        .rows;
    final Map<String, DownloadListRow> settledRows = <String, DownloadListRow>{
      for (final String key in entry.batchKeys)
        if (stored[key] case final DownloadListRow row) key: row,
    };
    if (settledRows.isEmpty) {
      clear(token);
      return;
    }
    state = <RotationEntry>[
      for (final RotationEntry e in state)
        if (e.token == token)
          RotationEntry(
            token: token,
            rowKey: e.rowKey,
            batchKeys: settledRows.keys.toSet(),
            settledRows: settledRows,
          )
        else
          e,
    ];
    _scheduleExpiry(token, isRetry: false);
  }

  void _scheduleExpiry(int token, {required bool isRetry}) {
    ref.read(optimismSchedulerProvider)(rotationOptimismTimeout, () {
      unawaited(_expire(token, isRetry: isRetry));
    });
  }

  /// Vence el plazo sin que llegara el orden real: se relee y se suelta cuando
  /// llega una lectura, en vez de devolver a ciegas una accion que salio bien.
  /// Si la espera era de una lectura anterior a la accion, el almacen la
  /// descarta y no cambia nada: se da otro plazo una sola vez y, si tampoco
  /// llega ninguna, se suelta avisando.
  Future<void> _expire(int token, {required bool isRetry}) async {
    if (!ref.mounted || _entryOf(token) == null) {
      return;
    }
    final ServerDownloadsController downloads = ref.read(
      serverDownloadsProvider.notifier,
    );
    final int landedBefore = downloads.readsLanded;
    await downloads.refreshUnlessReading();
    if (!ref.mounted || _entryOf(token) == null) {
      return;
    }
    final bool hasLanded = downloads.readsLanded != landedBefore;
    if (!hasLanded && !isRetry) {
      _scheduleExpiry(token, isRetry: true);
      return;
    }
    final bool rereadFailed =
        !hasLanded || ref.read(serverDownloadsProvider).hasError;
    clear(token);
    if (rereadFailed) {
      ref
          .read(toastControllerProvider.notifier)
          .show(AppStrings.downloadRequestFailed);
    }
  }

  RotationEntry? _entryOf(int token) {
    for (final RotationEntry entry in state) {
      if (entry.token == token) {
        return entry;
      }
    }
    return null;
  }

  void clear(int token) {
    if (!ref.mounted || _entryOf(token) == null) {
      return;
    }
    state = <RotationEntry>[
      for (final RotationEntry e in state)
        if (e.token != token) e,
    ];
  }
}

final NotifierProvider<RotationOptimismController, List<RotationEntry>>
rotationOptimismProvider =
    NotifierProvider<RotationOptimismController, List<RotationEntry>>(
      RotationOptimismController.new,
    );

/// Una diferida en «Matching…» tambien se sube (D-243): entra en la `Q` de su
/// lote junto a las encoladas.
bool _isRotatable(DownloadListRow r) =>
    (r.rowState == DownloadRowState.queued ||
        r.rowState == DownloadRowState.matching) &&
    r.queueWait != DownloadQueueWait.pausedByYou &&
    (r.reprioritizable ?? false);

bool _isInBatch(DownloadListRow r, String? bulkId) =>
    _isRotatable(r) && r.bulkId == bulkId;

/// Aplica cada rotacion de [entries], en el orden en que se pulsaron.
List<DownloadListRow> applyRotations(
  List<DownloadListRow> rows,
  List<RotationEntry> entries,
) {
  var result = rows;
  for (final RotationEntry entry in entries) {
    result = applyRotation(result, entry.rowKey);
  }
  return result;
}

/// Reproduce en [rows] lo que hace el servidor al rotar [rowKey] (ADR-0028
/// §5.1): la fila tocada pasa al frente de la `Q` de su lote y las que iban
/// delante van al final, cada grupo en su orden. Las filas de otros lotes, las
/// sueltas y las «Paused by you» no se mueven. Las filas en cola se renumeran
/// sobre toda la lista, en orden de pantalla; las «Matching…» no llevan `#n`.
///
/// El lote es el `bulkId` de la fila (el que gobierna su rango, V0). Sin lote
/// no se reordena. Si la fila ya va la primera de su lote no cambia nada, asi
/// que aplicarla sobre un orden que ya es el correcto es idempotente.
List<DownloadListRow> applyRotation(List<DownloadListRow> rows, String rowKey) {
  final int tappedIndex = rows.indexWhere(
    (DownloadListRow r) => r.key == rowKey,
  );
  if (tappedIndex < 0) {
    return rows;
  }
  final DownloadListRow tapped = rows[tappedIndex];
  if (tapped.bulkId == null || !_isInBatch(tapped, tapped.bulkId)) {
    return rows;
  }
  final List<int> slots = <int>[
    for (int i = 0; i < rows.length; i++)
      if (_isInBatch(rows[i], tapped.bulkId)) i,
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
    result[slots[n]] = reordered[n];
  }
  return _renumberQueue(result);
}

/// El servidor numera `#n` sobre todas las filas en cola de la lista, de todos
/// los lotes y en el orden en que se muestran; las «Matching…» no llevan
/// numero. Al mover una fila cambia la numeracion de los otros lotes
/// intercalados, asi que se reparten los numeros que ya habia (en una lista
/// completa, 1..n) entre esas mismas filas, en orden de pantalla.
List<DownloadListRow> _renumberQueue(List<DownloadListRow> rows) {
  bool takesNumber(DownloadListRow r) =>
      r.rowState == DownloadRowState.queued && r.queuePosition != null;
  final Iterator<int> numbers = (<int>[
    for (final DownloadListRow r in rows)
      if (takesNumber(r)) r.queuePosition!,
  ]..sort()).iterator;
  return <DownloadListRow>[
    for (final DownloadListRow r in rows)
      if (takesNumber(r) && numbers.moveNext())
        r.withQueuePosition(numbers.current)
      else
        r,
  ];
}
