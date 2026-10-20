/// "Download all" / "Cancel download" de una lista contra el servidor real
/// (M14 C4a, `m14-download-all.md` §5). Un solo sitio para las dos pantallas:
/// el hero móvil y el de escritorio pintan el mismo [BulkDownloadButton].
///
/// Cubre playlist y álbum del catálogo. Liked y álbum externo son C4b.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/bulk_downloads_repository.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/playlists_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_scaffold.dart';

/// Si la cabecera de [list] enseña el botón: con lote activo siempre (cancelar el
/// lote propio no exige permiso, el servidor decide); si no, solo con algo que
/// pedir y `downloads.request` (como las acciones de fila).
bool showsBulkDownloadButton(WidgetRef ref, TrackList list) {
  if (list.hasActiveBulk) {
    return true;
  }
  final bool canRequest = ref
      .watch(sessionControllerProvider)
      .permissions
      .contains(Permission.downloadsRequest);
  return canRequest && hasSomethingToDownload(list);
}

/// El botón de cabecera: "Cancel download" con un lote activo (D-218), si no
/// "Download all". Los llamadores lo montan solo si [showsBulkDownloadButton].
class BulkDownloadButton extends ConsumerWidget {
  const BulkDownloadButton({required this.list, super.key});

  final TrackList list;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (list.hasActiveBulk) {
      return HeroSquareButton(
        icon: Icons.close_rounded,
        tooltip: AppStrings.albumCancelDownload,
        onPressed: () => cancelBulkDownload(ref, list),
      );
    }
    final bool canStart = list.supportsBulkDownload && list.bulkSource != null;
    return HeroSquareButton(
      icon: Icons.download_rounded,
      tooltip: AppStrings.albumDownloadAll,
      onPressed: canStart ? () => startBulkDownload(ref, list) : null,
      disabledReason: canStart
          ? null
          : AppStrings.catalogDownloadAllDisabledHint,
    );
  }
}

/// Pide al servidor descargar lo que falta de [list] y refresca la lista para
/// que `active_bulk` y las filas se actualicen.
Future<void> startBulkDownload(WidgetRef ref, TrackList list) async {
  final BulkSource? source = list.bulkSource;
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (source == null || baseUrl == null) {
    return;
  }
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final BulkDownloadsResult<StartBulkOutcome> result = await ref
      .read(bulkDownloadsRepositoryProvider)
      .start(baseUrl: baseUrl, source: source);
  switch (result) {
    case BulkDownloadsSuccess(:final value):
      toast.show(switch (value) {
        BulkCreated() || BulkJoined() => AppStrings.downloadAllRequested,
        BulkNothingMissing() => AppStrings.downloadAllNothingMissing,
      });
    case BulkDownloadsFailure(:final code):
      toast.show(_failureMessage(code));
  }
  await _refreshList(ref, source);
}

/// Cancela el lote activo de [list] y refresca la lista.
Future<void> cancelBulkDownload(WidgetRef ref, TrackList list) async {
  final ActiveBulk? active = list.activeBulk;
  final BulkSource? source = list.bulkSource;
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (active == null || source == null || baseUrl == null) {
    return;
  }
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final BulkDownloadsResult<BulkSummary> result = await ref
      .read(bulkDownloadsRepositoryProvider)
      .cancel(baseUrl: baseUrl, bulkId: active.id);
  switch (result) {
    case BulkDownloadsSuccess():
      toast.show(AppStrings.downloadCancelled);
    case BulkDownloadsFailure(:final code):
      toast.show(_failureMessage(code));
  }
  await _refreshList(ref, source);
}

String _failureMessage(BulkDownloadsErrorCode code) => switch (code) {
  BulkDownloadsErrorCode.network => AppStrings.downloadRequestFailed,
  BulkDownloadsErrorCode.rateLimited => AppStrings.downloadQuotaExceeded,
  _ => AppStrings.downloadRequestInvalid,
};

/// Vuelve a pedir la lista a su controlador. Un 404 también la refresca: la
/// pantalla se entera de que la lista ya no existe.
Future<void> _refreshList(WidgetRef ref, BulkSource source) {
  switch (source.kind) {
    case BulkSourceKind.playlist:
      return ref
          .read(playlistsControllerProvider.notifier)
          .openDetail(source.id);
    case BulkSourceKind.album:
      return ref
          .read(serverCatalogControllerProvider.notifier)
          .loadAlbum(source.id);
    case BulkSourceKind.liked:
    case BulkSourceKind.externalAlbum:
    case BulkSourceKind.unknown:
      return Future<void>.value();
  }
}
