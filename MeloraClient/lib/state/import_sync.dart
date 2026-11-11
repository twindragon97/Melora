/// Importaciones de Spotify en segundo plano (M20 C5, `m20-spotify-import.md`
/// §1.9 y §4.2).
///
/// - Escucha `playlist_import.changed`, que **sólo avisa**: relee
///   `GET /me/spotify-imports/{id}`. Las relecturas se agrupan: como mucho una
///   en vuelo y una pendiente por importación, así una ráfaga cuesta dos
///   lecturas, no una por evento.
/// - Al arrancar y en cada `hello` pide `?active=true` y recupera las
///   importaciones que este cliente había olvidado (salir durante `starting`
///   pierde el id).
/// - Sin canal en tiempo real, relee las activas cada [importBackupInterval].
/// - Al terminar una importación que seguía activa, avisa **una vez** con
///   «Open playlist» (y «Needs your pick» si quedan elecciones), salvo que la
///   pantalla de progreso de esa importación esté abierta.
///
/// Los avisos de «terminada» sólo salen por el canal o por el respaldo de este
/// notifier, nunca en la primera foto (D-274).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/routing/routes.dart';
import '../data/api/realtime_channel.dart';
import '../data/api/realtime_events.dart';
import '../data/api/spotify_imports_repository.dart' as api;
import '../ui/strings/app_strings.dart';
import 'import_controller.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';
import 'session_ending.dart';
import 'toast_controller.dart';

/// Cada cuánto se relee una importación activa cuando no hay canal.
const Duration importBackupInterval = Duration(seconds: 5);

/// Adónde navegan los botones del aviso. Lo fija `MeloraApp` con su router; el
/// estado no conoce a `go_router`.
class ImportNavigation {
  void Function(String location)? go;
}

final Provider<ImportNavigation> importNavigationProvider =
    Provider<ImportNavigation>((Ref ref) => ImportNavigation());

class ImportSyncState {
  const ImportSyncState({
    this.active = const <String, api.SpotifyImport>{},
    this.changes = const <String, int>{},
  });

  /// Importaciones sin terminar, por id, con su última lectura.
  final Map<String, api.SpotifyImport> active;

  /// Avisos recibidos por importación: quien enseña una playlist con
  /// `active_import` relee su detalle cuando sube el contador.
  final Map<String, int> changes;
}

final NotifierProvider<ImportSync, ImportSyncState> importSyncProvider =
    NotifierProvider<ImportSync, ImportSyncState>(ImportSync.new);

class ImportSync extends Notifier<ImportSyncState> {
  StreamSubscription<RealtimeEvent>? _subscription;
  final Set<String> _inFlight = <String>{};
  final Set<String> _dirty = <String>{};
  final Set<String> _announced = <String>{};
  bool _backupScheduled = false;

  /// Sube en cada `build`. Riverpod reconstruye este notifier al cambiar de
  /// usuario **conservando la instancia** (y `ref.mounted` sigue en `true`),
  /// así que los campos de arriba y los temporizadores de una sesión anterior
  /// siguen vivos si no se descartan.
  int _epoch = 0;

  @override
  ImportSyncState build() {
    _epoch++;
    _inFlight.clear();
    _dirty.clear();
    _announced.clear();
    _backupScheduled = false;
    ref.onDispose(() {
      unawaited(_subscription?.cancel());
      _subscription = null;
    });
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null || ref.watch(sessionEndingProvider)) {
      return const ImportSyncState();
    }
    ref.read(realtimeChannelControllerProvider);
    _subscription = ref
        .read(realtimeChannelControllerProvider.notifier)
        .events
        .listen(_onEvent);
    unawaited(Future<void>.microtask(_recover));
    return const ImportSyncState();
  }

  String? get _userId => ref.read(sessionControllerProvider).user?.id;

  /// `false` si, mientras esperaba al servidor, cambió el usuario o la sesión
  /// (el mismo usuario puede salir y volver a entrar): la respuesta
  /// es de otra sesión y no debe tocar el estado de ésta (C-M6).
  bool _isSameSession(String? userId, int epoch) =>
      ref.mounted && userId == _userId && epoch == _epoch;

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  api.SpotifyImportsRepository get _repository =>
      ref.read(api.spotifyImportsRepositoryProvider);

  void _onEvent(RealtimeEvent event) {
    switch (event) {
      case PlaylistImportChangedEvent():
        final Map<String, int> changes = Map<String, int>.of(state.changes);
        changes[event.importId] = (changes[event.importId] ?? 0) + 1;
        state = ImportSyncState(active: state.active, changes: changes);
        unawaited(_reread(event.importId));
      case RealtimeHello():
        unawaited(_recover());
      case DownloadsSnapshotEvent():
      case DownloadsChangedEvent():
      case DownloadProgressEvent():
      case AdminDownloadsQueueChangedEvent():
      case AdminDownloadsAccountChangedEvent():
      case AdminDownloadProgressEvent():
      case ArtworkChangedEvent():
      case AccountLinkChangedEvent():
      case LastFmScrobblingChangedEvent():
      case LovedSyncChangedEvent():
      case PersonalizationStatusChangedEvent():
      case PersonalizationInvalidatedEvent():
      case AccountStatusChangedEvent():
      case AccountPermissionsChangedEvent():
      case SessionRevokedEvent():
      case ReauthorizeRequiredEvent():
      case StreamClosingEvent():
        break;
    }
  }

  /// `?active=true`: recupera lo que el cliente no sabía que seguía vivo.
  Future<void> _recover() async {
    final String? baseUrl = _baseUrl;
    final String? userId = _userId;
    final int epoch = _epoch;
    if (baseUrl == null || !ref.mounted) {
      return;
    }
    final api.SpotifyImportResult<List<api.SpotifyImport>> result =
        await _repository.listActive(baseUrl: baseUrl);
    if (!_isSameSession(userId, epoch)) {
      return;
    }
    if (result case api.SpotifyImportSuccess(:final value)) {
      final Set<String> listed = <String>{
        for (final api.SpotifyImport job in value) job.id,
      };
      // Lo que seguía en `active` y ya no viene terminó o falló durante el
      // corte: se relee para quitarlo y avisar (C-M1).
      final List<String> missing = <String>[
        for (final String id in state.active.keys)
          if (!listed.contains(id)) id,
      ];
      final Map<String, api.SpotifyImport> active = Map.of(state.active);
      for (final api.SpotifyImport job in value) {
        if (job.state.isActive) {
          active[job.id] = job;
        }
      }
      state = ImportSyncState(active: active, changes: state.changes);
      _scheduleBackup();
      for (final String id in missing) {
        unawaited(_reread(id));
      }
    }
  }

  /// Como mucho una lectura en vuelo y una pendiente por importación.
  Future<void> _reread(String importId) async {
    if (!_inFlight.add(importId)) {
      _dirty.add(importId);
      return;
    }
    final String? baseUrl = _baseUrl;
    final String? userId = _userId;
    final int epoch = _epoch;
    if (baseUrl == null) {
      _inFlight.remove(importId);
      return;
    }
    final api.SpotifyImportResult<api.SpotifyImport> result = await _repository
        .get(baseUrl: baseUrl, importId: importId);
    if (!_isSameSession(userId, epoch)) {
      return;
    }
    _inFlight.remove(importId);
    if (result case api.SpotifyImportSuccess(:final value)) {
      _apply(value);
    }
    if (_dirty.remove(importId)) {
      await _reread(importId);
    }
  }

  /// Una importación recién creada en este cliente (la pantalla de progreso la
  /// suelta con «Continue in background»): entra en `active` aunque no haya
  /// canal, y el respaldo la sigue (C-M2).
  void track(api.SpotifyImport job) => _apply(job);

  void _apply(api.SpotifyImport job) {
    final bool wasTracked =
        state.active.containsKey(job.id) ||
        ref.read(importControllerProvider).activeImportId == job.id;
    final Map<String, api.SpotifyImport> active = Map.of(state.active);
    if (job.state.isActive) {
      active[job.id] = job;
    } else {
      active.remove(job.id);
    }
    state = ImportSyncState(active: active, changes: state.changes);
    if (job.state.isActive) {
      _scheduleBackup();
      return;
    }
    if (wasTracked && _announced.add(job.id)) {
      _announce(job);
    }
  }

  void _announce(api.SpotifyImport job) {
    if (ref.read(importControllerProvider.notifier).isScreenOpen &&
        ref.read(importControllerProvider).activeImportId == job.id) {
      return;
    }
    final ImportNavigation navigation = ref.read(importNavigationProvider);
    final String name = job.name ?? '';
    final String? playlistId = job.playlistId;
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    if (job.state == api.SpotifyImportState.failed) {
      toast.showWithActions(AppStrings.importFailedToast(name), <ToastAction>[
        ToastAction(
          label: AppStrings.importTryAgain,
          onPressed: () =>
              navigation.go?.call(Routes.importSpotifyFrom(job.spotifyUrl)),
        ),
      ]);
      return;
    }
    if (playlistId == null) {
      toast.show(AppStrings.importFinishedToast(name));
      return;
    }
    void open() => navigation.go?.call(Routes.playlist(playlistId));
    toast.showWithActions(AppStrings.importFinishedToast(name), <ToastAction>[
      ToastAction(label: AppStrings.importOpenPlaylist, onPressed: open),
      // No hay ruta de playlist filtrada por elecciones: abre la playlist, donde
      // las filas «Needs your pick» son pulsables (decisión de C5).
      if (job.counts.needsPick > 0)
        ToastAction(label: AppStrings.unresolvedNeedsPick, onPressed: open),
    ]);
  }

  /// Respaldo sin canal: relee las activas mientras haya alguna.
  void _scheduleBackup() {
    if (_backupScheduled || state.active.isEmpty) {
      return;
    }
    _backupScheduled = true;
    final int epoch = _epoch;
    ref.read(importSchedulerProvider)(importBackupInterval, () {
      if (!ref.mounted || epoch != _epoch) {
        return;
      }
      _backupScheduled = false;
      if (state.active.isEmpty) {
        return;
      }
      if (ref.read(realtimeChannelControllerProvider) is! RealtimeOpen) {
        for (final String id in state.active.keys.toList()) {
          unawaited(_reread(id));
        }
      }
      _scheduleBackup();
    });
  }
}
