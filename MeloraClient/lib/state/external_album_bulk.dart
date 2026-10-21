/// Lote de "Download all" de la página de un álbum externo (M14 C4b).
///
/// La página sale del proveedor y gasta cupo cada vez que se pide, así que no
/// se vuelve a pedir para enterarse del lote. En su lugar el lote se adopta de
/// la respuesta de crear o cancelar y se sondea con `GET /me/bulk-downloads/{id}`
/// (sólo base de datos) mientras esté activo, con la misma rampa y pausa que el
/// resto de sondeos de descargas.
///
/// Nunca cambia de estado de forma síncrona desde `build` de un widget: el
/// primer tick llega por el planificador, no por [track].
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/bulk_downloads_repository.dart';
import 'download_sync_store.dart';
import 'server_catalog_controller.dart'
    show albumPollSchedulerProvider, pollBackoffDelay, pollRampUpDelay;
import 'session_controller.dart';

/// Estado de lote que el servidor ya no conoce o no deja leer: se da por
/// terminado para no sondear para siempre un lote que nadie va a poder cancelar.
const BulkState _unreachableBulkState = BulkState.cancelled;

class ExternalAlbumBulk extends Notifier<ActiveBulk?> {
  ExternalAlbumBulk(this.browseId);

  final String browseId;

  /// El lote conocido: el de la página al abrirla, o el último adoptado o leído.
  ActiveBulk? _known;

  /// Cada programación sube éste: un tick con un número viejo se ignora.
  int _tickGeneration = 0;
  int _rampUpIndex = 0;
  int _consecutiveErrors = 0;
  bool _isPaused = false;

  @override
  ActiveBulk? build() {
    // Registrado primero, antes de cualquier `watch`: al cambiar de usuario
    // Riverpod reconstruye esta misma instancia, así que los campos no se
    // reinician solos y el lote del usuario anterior seguiría "conocido".
    ref.onDispose(() {
      _tickGeneration++;
      _known = null;
      _isPaused = false;
      _rampUpIndex = 0;
      _consecutiveErrors = 0;
    });
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    return null;
  }

  /// El lote que dice la página al abrirse. No pisa uno ya adoptado.
  void track(ActiveBulk? pageBulk) {
    if (state != null || _known != null || pageBulk == null) {
      return;
    }
    _known = pageBulk;
    _scheduleNext();
  }

  /// Adopta el lote que devolvió crear (o unirse) o cancelar.
  void adopt(BulkSummary bulk) {
    final ActiveBulk adopted = ActiveBulk(id: bulk.id, state: bulk.state);
    _known = adopted;
    state = adopted;
    _rampUpIndex = 0;
    _consecutiveErrors = 0;
    _scheduleNext();
  }

  void pause() {
    _isPaused = true;
    _tickGeneration++;
  }

  /// Al volver a primer plano lo visible es viejo: se pregunta ya.
  void resume() {
    if (!_isPaused) {
      return;
    }
    _isPaused = false;
    if (_isActive) {
      unawaited(_poll());
    }
  }

  /// Relee el lote conocido a petición del almacén de descargas (M19 C5b): la
  /// página del proveedor no se vuelve a pedir, así que su `active_bulk` solo
  /// se actualiza leyendo el lote. En pausa, no hace nada. Sin lote conocido o
  /// con uno que ya no está activo, adopta el lote activo de este álbum que el
  /// almacén ya tenga, aunque su id sea otro (uno lanzado desde otro
  /// dispositivo, o uno nuevo tras acabar el anterior), y arranca su sondeo.
  void refresh() {
    if (_isPaused) {
      return;
    }
    if ((_known == null || !_isActive) && _adoptFromStore()) {
      return;
    }
    if (_known != null) {
      unawaited(_poll());
    }
  }

  bool _adoptFromStore() {
    for (final Map<String, Object?> bulk
        in ref.read(downloadSyncStoreProvider).bulks) {
      final Object? source = bulk['source'];
      final Object? id = bulk['id'];
      if (source is! Map<String, Object?> ||
          source['kind'] != BulkSourceKind.externalAlbum.wire ||
          source['id'] != browseId ||
          id is! String) {
        continue;
      }
      final ActiveBulk found = ActiveBulk(
        id: id,
        state: BulkState.fromWire(bulk['state']),
      );
      if (found.state.isActive) {
        _known = found;
        state = found;
        _rampUpIndex = 0;
        _consecutiveErrors = 0;
        _scheduleNext();
        return true;
      }
    }
    return false;
  }

  bool get _isActive => _known?.state.isActive ?? false;

  void _scheduleNext() {
    if (_isPaused || !_isActive) {
      return;
    }
    final Duration delay = _consecutiveErrors > 0
        ? pollBackoffDelay(_consecutiveErrors)
        : pollRampUpDelay(_rampUpIndex++);
    _tickGeneration++;
    final int tickGeneration = _tickGeneration;
    ref.read(albumPollSchedulerProvider)(delay, () {
      if (!ref.mounted || tickGeneration != _tickGeneration || _isPaused) {
        return;
      }
      unawaited(_poll());
    });
  }

  Future<void> _poll() async {
    final ActiveBulk? known = _known;
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (known == null || baseUrl == null) {
      return;
    }
    final int generation = ++_tickGeneration;
    final BulkDownloadsResult<BulkSummary> result = await ref
        .read(bulkDownloadsRepositoryProvider)
        .get(baseUrl: baseUrl, bulkId: known.id);
    if (!ref.mounted || generation != _tickGeneration) {
      return;
    }
    switch (result) {
      case BulkDownloadsSuccess(:final value):
        _consecutiveErrors = 0;
        _known = ActiveBulk(id: known.id, state: value.state);
        state = _known;
      case BulkDownloadsFailure(:final code):
        if (code == BulkDownloadsErrorCode.notFound ||
            code == BulkDownloadsErrorCode.forbidden) {
          _known = ActiveBulk(id: known.id, state: _unreachableBulkState);
          state = _known;
        } else {
          _consecutiveErrors++;
        }
    }
    _scheduleNext();
  }
}

final externalAlbumBulkProvider = NotifierProvider.autoDispose
    .family<ExternalAlbumBulk, ActiveBulk?, String>(ExternalAlbumBulk.new);
