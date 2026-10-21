/// Relectura de la cabecera de una lista cuando el almacén de descargas dice
/// que algo suyo cambió (M19 C5b, `docs/specifications/m19-realtime.md` §3,
/// «Consumidores»).
///
/// `download_summary` y `active_bulk` solo los trae la lectura de la lista: el
/// almacén no los recalcula. Cuando llega un lote de su `source` o cambia una
/// fila suya, la lista se vuelve a pedir una vez, un segundo después del último
/// cambio (cada cambio nuevo reinicia la espera: sale solo la última), o a más
/// tardar [kListHeaderRefreshMaxDelay] después del primero si no cesan.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/downloads_responses.dart';
import '../../domain/bulk.dart';
import '../../domain/track_list.dart';
import '../../state/download_sync_store.dart';
import 'download_row_overlay.dart' show downloadStoreKeyOf;

const Duration kListHeaderRefreshDelay = Duration(seconds: 1);

/// Espera máxima desde el primer cambio pendiente: con cambios seguidos cada
/// menos de [kListHeaderRefreshDelay] (un «Download all» largo) la espera por
/// silencio no vencería nunca y la cabecera no se releería durante la ráfaga
/// (M19 R14-B3).
const Duration kListHeaderRefreshMaxDelay = Duration(seconds: 5);

/// `true` si pasar de [previous] a [current] cambia algo de la lista de
/// [source] y [items]: un lote suyo nuevo o distinto, o una fila suya que
/// entra, sale o cambia de `row_state`. [items] solo se evalúa si cambió alguna
/// fila.
///
/// El progreso (mismo `row_state`, otros bytes) no cuenta: no cambia la
/// cabecera, y llega varias veces por segundo.
bool downloadStoreChangeTouchesList(
  DownloadSyncState previous,
  DownloadSyncState current, {
  required BulkSource source,
  required List<TrackListItem> Function() items,
}) {
  if (_hasChangedBulkOf(previous, current, source)) {
    return true;
  }
  final Set<String> changedKeys = _changedRowKeys(previous, current);
  if (changedKeys.isEmpty) {
    return false;
  }
  // La fila externa que el servidor identificó cambia de clave: se busca
  // también por la clave que el índice le da.
  for (final TrackListItem item in items()) {
    final String key = downloadStoreKeyOf(item);
    if (changedKeys.contains(key)) {
      return true;
    }
    if (!item.track.isExternal) {
      continue;
    }
    // Al salir de la foto REST la fila pierde su entrada del índice en la misma
    // transición: el índice de antes también la resuelve (M19 C9b-M1).
    final String? currentKey = current.externalKeys[item.track.id];
    final String? previousKey = previous.externalKeys[item.track.id];
    if ((currentKey != null && changedKeys.contains(currentKey)) ||
        (previousKey != null && changedKeys.contains(previousKey))) {
      return true;
    }
  }
  return false;
}

bool _isBulkOf(Map<String, Object?> bulk, BulkSource source) {
  final Object? raw = bulk['source'];
  return raw is Map<String, Object?> &&
      raw['kind'] == source.kind.wire &&
      raw['id'] == source.id;
}

bool _hasChangedBulkOf(
  DownloadSyncState previous,
  DownloadSyncState current,
  BulkSource source,
) {
  if (identical(previous.bulks, current.bulks)) {
    return false;
  }
  final Map<Object?, String> before = <Object?, String>{
    for (final Map<String, Object?> bulk in previous.bulks)
      if (_isBulkOf(bulk, source)) bulk['id']: jsonEncode(bulk),
  };
  for (final Map<String, Object?> bulk in current.bulks) {
    if (_isBulkOf(bulk, source) && before[bulk['id']] != jsonEncode(bulk)) {
      return true;
    }
  }
  return false;
}

/// Claves de fila que entraron, salieron o cambiaron de `row_state`.
Set<String> _changedRowKeys(
  DownloadSyncState previous,
  DownloadSyncState current,
) {
  final Set<String> changed = <String>{};
  for (final MapEntry<String, DownloadListRow> entry in current.rows.entries) {
    if (previous.rows[entry.key]?.rowState != entry.value.rowState) {
      changed.add(entry.key);
    }
  }
  for (final String key in previous.rows.keys) {
    if (!current.rows.containsKey(key)) {
      changed.add(key);
    }
  }
  for (final MapEntry<String, String> entry in current.departed.entries) {
    if (previous.departed[entry.key] != entry.value) {
      changed.add(entry.key);
    }
  }
  return changed;
}

/// Escucha el almacén y programa [onRefresh] un segundo después del último
/// cambio que toque la lista, y [onResync] (o [onRefresh] si no se da) un
/// segundo después de cada foto del canal (`resyncRevision`): una foto no trae
/// información de las filas que salieron, así que la lista vuelve a leer (M19
/// §3, «Modelo de `departed`», regla c). La foto del canal relee siempre, aunque
/// sea igual al almacén: lo ocurrido en el hueco de continuidad no está en ella.
/// La pantalla lo crea al abrirse y lo cierra con [dispose], que cancela la
/// relectura pendiente.
///
/// Sin [source] (una página sin lotes, como el artista externo) los cambios
/// estructurales no cuentan y sólo manda la foto del canal.
class ListHeaderRefresh {
  ListHeaderRefresh({
    required WidgetRef ref,
    required this.source,
    required this.items,
    required this.onRefresh,
    void Function()? onResync,
    this.delay = kListHeaderRefreshDelay,
    this.maxDelay = kListHeaderRefreshMaxDelay,
  }) : onResync = onResync ?? onRefresh {
    _lastState = ref.read(downloadSyncStoreProvider);
    // Se escucha solo el contador estructural: un tick de progreso trae un mapa
    // `rows` nuevo y no debe costar recorrer el almacén ni reconstruir la lista.
    _subscription = ref.listenManual<int>(
      downloadSyncStoreProvider.select(
        (DownloadSyncState state) => state.structuralRevision,
      ),
      (_, _) => _onStructuralChange(ref.read(downloadSyncStoreProvider)),
    );
    _resyncSubscription = ref.listenManual<int>(
      downloadSyncStoreProvider.select(
        (DownloadSyncState state) => state.resyncRevision,
      ),
      (_, _) {
        _isResyncPending = true;
        _schedule();
      },
    );
  }

  final BulkSource? source;

  /// Las filas de la lista tal como están ahora: se piden en cada cambio, no
  /// se capturan, porque la lista se relee y cambia.
  final List<TrackListItem> Function() items;
  final void Function() onRefresh;
  final void Function() onResync;
  final Duration delay;
  final Duration maxDelay;

  late final ProviderSubscription<int> _subscription;
  late final ProviderSubscription<int> _resyncSubscription;

  /// El estado con que se comparó por última vez; el progreso no lo avanza.
  late DownloadSyncState _lastState;
  Timer? _timer;

  /// Vence [maxDelay] después del primer cambio de la ventana pendiente y no se
  /// reinicia con los siguientes.
  Timer? _maxTimer;

  /// Hay una foto del canal sin atender: al vencer la espera se usa [onResync],
  /// que cubre también lo que habría leído [onRefresh].
  bool _isResyncPending = false;

  void _onStructuralChange(DownloadSyncState next) {
    final DownloadSyncState previous = _lastState;
    _lastState = next;
    final BulkSource? listSource = source;
    if (listSource == null ||
        !downloadStoreChangeTouchesList(
          previous,
          next,
          source: listSource,
          items: items,
        )) {
      return;
    }
    _schedule();
  }

  void _schedule() {
    _timer?.cancel();
    _timer = Timer(delay, _fire);
    _maxTimer ??= Timer(maxDelay, _fire);
  }

  void _fire() {
    _timer?.cancel();
    _timer = null;
    _maxTimer?.cancel();
    _maxTimer = null;
    if (_isResyncPending) {
      _isResyncPending = false;
      onResync();
      return;
    }
    onRefresh();
  }

  void dispose() {
    _timer?.cancel();
    _timer = null;
    _maxTimer?.cancel();
    _maxTimer = null;
    _subscription.close();
    _resyncSubscription.close();
  }
}
