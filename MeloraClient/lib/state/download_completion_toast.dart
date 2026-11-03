/// Aviso al terminar una descarga o un lote (M16 C4,
/// `docs/specifications/m16-progress.md` §5).
///
/// Sólo mira transiciones entre dos lecturas vivas de [downloadSyncStoreProvider]:
/// nada en la primera foto ni al resincronizar tras perder el canal. No hay
/// sondeo propio.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../data/api/catalog_responses.dart' show DownloadSummaryResponse;
import '../data/api/mixes_repository.dart' show MixSummary;
import '../domain/bulk.dart';
import '../ui/strings/app_strings.dart';
import 'download_sync_store.dart';
import 'mixes_providers.dart' show mixesProvider;
import 'playlists_controller.dart';
import 'saved_albums_controller.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Nombre de la lista de un lote, o `null` si el cliente no la tiene cargada.
typedef BulkListNameResolver = String? Function(BulkSource source);

final Provider<BulkListNameResolver> bulkListNameResolverProvider =
    Provider<BulkListNameResolver>((Ref ref) {
      return (BulkSource source) {
        switch (source.kind) {
          case BulkSourceKind.liked:
            return AppStrings.libraryLikedSongs;
          case BulkSourceKind.playlist:
            for (final playlist
                in ref.read(playlistsControllerProvider).playlists) {
              if (playlist.id == source.id) {
                return playlist.name;
              }
            }
            return null;
          case BulkSourceKind.album:
          case BulkSourceKind.externalAlbum:
            for (final entry
                in ref.read(savedAlbumsControllerProvider).entries) {
              if (entry.album.id == source.id ||
                  entry.album.browseId == source.id) {
                return entry.album.title;
              }
            }
            return null;
          case BulkSourceKind.mix:
            final MixSummary? mix = ref
                .read(mixesProvider)
                .value
                ?.where((MixSummary m) => m.id == source.id)
                .firstOrNull;
            return mix == null
                ? null
                : AppStrings.mixCardTitle(mix.kind.name, mix.slot);
          case BulkSourceKind.unknown:
            return null;
        }
      };
    });

/// Hay que vigilarlo desde cada shell (móvil y escritorio): `ref.watch` lo
/// mantiene vivo y escucha el almacén.
final Provider<void> downloadCompletionToastsProvider = Provider<void>((
  Ref ref,
) {
  // Claves que se han visto alguna vez como fila diferida de un lote: al
  // empezar a descargar pierden `bulk_id`, y no deben avisar una a una.
  // Se recrea al cambiar de usuario para no arrastrar claves de otra sesión.
  ref.watch(
    sessionControllerProvider.select((SessionState state) => state.user?.id),
  );
  final Set<String> batchKeys = <String>{};
  ref.listen<DownloadSyncState>(downloadSyncStoreProvider, (
    DownloadSyncState? previous,
    DownloadSyncState next,
  ) {
    for (final MapEntry<String, DownloadListRow> entry in next.rows.entries) {
      if (entry.value.bulkId != null) {
        batchKeys.add(entry.key);
      }
    }
    if (previous == null) {
      return;
    }
    final String? message = completionToastMessage(
      previous,
      next,
      batchKeys: batchKeys,
      resolveName: ref.read(bulkListNameResolverProvider),
    );
    // Ya salieron: si la pista vuelve a descargarse suelta, debe avisar.
    batchKeys.removeAll(next.departed.keys);
    if (message != null) {
      ref.read(toastControllerProvider.notifier).show(message);
    }
  });
});

/// El texto del aviso que produce la transición [previous] -> [next], o `null`.
/// Si terminan un lote y una suelta a la vez, gana el lote.
String? completionToastMessage(
  DownloadSyncState previous,
  DownloadSyncState next, {
  required Set<String> batchKeys,
  required BulkListNameResolver resolveName,
}) {
  if (!previous.hasRowsSnapshot ||
      next.resyncRevision != previous.resyncRevision) {
    return null;
  }
  return _batchMessage(previous, next, resolveName) ??
      _singleMessage(previous, next, batchKeys);
}

String? _batchMessage(
  DownloadSyncState previous,
  DownloadSyncState next,
  BulkListNameResolver resolveName,
) {
  final Map<Object?, Map<String, Object?>> before =
      <Object?, Map<String, Object?>>{
        for (final Map<String, Object?> bulk in previous.bulks)
          bulk['id']: bulk,
      };
  for (final Map<String, Object?> bulk in next.bulks) {
    final Map<String, Object?>? old = before[bulk['id']];
    if (old == null || !BulkState.fromWire(old['state']).isActive) {
      continue;
    }
    final BulkState state = BulkState.fromWire(bulk['state']);
    if (state != BulkState.completed &&
        state != BulkState.completedWithErrors &&
        state != BulkState.partiallyCompleted) {
      continue;
    }
    final DownloadSummaryResponse? summary = DownloadSummaryResponse.tryParse(
      bulk['download_summary'],
    );
    final Object? rawSource = bulk['source'];
    final BulkSource? source = rawSource is Map<String, dynamic>
        ? BulkSource.fromJson(rawSource)
        : null;
    final int total = summary?.total ?? (bulk['item_count'] as int? ?? 0);
    final String subject =
        (source == null ? null : resolveName(source)) ??
        AppStrings.toastSongsCount(total);
    if (state == BulkState.completed || summary == null) {
      return AppStrings.toastOnYourServer(subject);
    }
    return AppStrings.toastBatchPartial(summary.available, total, subject);
  }
  return null;
}

String? _singleMessage(
  DownloadSyncState previous,
  DownloadSyncState next,
  Set<String> batchKeys,
) {
  // Con un lote en marcha las filas de sus pistas ya han perdido `bulk_id` y no
  // se distinguen de una suelta: se prefiere no avisar a avisar pista a pista.
  // Un lote esperando elecciones no descarga nada: no silencia las sueltas.
  final bool batchWasRunning = previous.bulks.any(
    (Map<String, Object?> bulk) =>
        BulkState.fromWire(bulk['state']) == BulkState.inProgress,
  );
  if (batchWasRunning) {
    return null;
  }
  String? message;
  for (final MapEntry<String, String> gone in next.departed.entries) {
    final DownloadListRow? row = previous.rows[gone.key];
    if (gone.value != 'available' ||
        previous.departed[gone.key] == 'available' ||
        row == null ||
        row.bulkId != null ||
        batchKeys.contains(gone.key)) {
      continue;
    }
    final String title = row.displaySnapshot?.title ?? '';
    message = title.isEmpty
        ? AppStrings.searchOnYourServer
        : AppStrings.toastOnYourServer(title);
  }
  return message;
}
