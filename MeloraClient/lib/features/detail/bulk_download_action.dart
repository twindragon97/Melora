/// "Download all" / "Cancel download" de una lista contra el servidor real
/// (M14 C4a, `m14-download-all.md` §5). Un solo sitio para las dos pantallas:
/// el hero móvil y el de escritorio pintan el mismo [BulkDownloadButton].
///
/// Cubre playlist, álbum del catálogo, Liked y álbum externo (C4b).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/melora_shell.dart';
import '../../data/api/bulk_downloads_repository.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/external_album_bulk.dart';
import '../../state/liked_songs_controller.dart';
import '../../state/playlists_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/primary_button.dart';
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
      onPressed: canStart ? () => startBulkDownload(context, ref, list) : null,
      disabledReason: canStart
          ? null
          : AppStrings.catalogDownloadAllDisabledHint,
    );
  }
}

/// Pide al servidor descargar lo que falta de [list] y refresca la lista para
/// que `active_bulk` y las filas se actualicen.
///
/// Solo el álbum externo tiene tope diario (D-219, `m14-download-all.md` §5):
/// antes de pedir consulta el `preview` y, si parte de las canciones quedaría
/// para después, enseña el aviso y pide con `acknowledgeDeferral` al confirmar.
/// Un 409 al pedir (los números cambiaron, o se pidió sin vista previa) vuelve a
/// enseñar el aviso con los números del 409.
///
/// Devuelve `null` si no se pidió nada (sin fuente, aviso cancelado o contexto
/// ya desmontado); si el `preview` falla, el fallo, tras su toast.
Future<BulkDownloadsResult<StartBulkOutcome>?> startBulkDownload(
  BuildContext context,
  WidgetRef ref,
  TrackList list,
) async {
  final BulkSource? source = list.bulkSource;
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (source == null || baseUrl == null) {
    return null;
  }
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final BulkDownloadsRepository repository = ref.read(
    bulkDownloadsRepositoryProvider,
  );
  bool acknowledgeDeferral = false;
  if (source.kind == BulkSourceKind.externalAlbum) {
    final BulkDownloadsResult<BulkPreview> preview = await repository.preview(
      baseUrl: baseUrl,
      source: source,
    );
    switch (preview) {
      case BulkDownloadsFailure(:final code):
        toast.show(_failureMessage(code));
        return BulkDownloadsFailure<StartBulkOutcome>(code);
      case BulkDownloadsSuccess(:final value):
        final int later = value.later ?? 0;
        if (!value.wouldJoin && later > 0) {
          if (!context.mounted ||
              !await _confirmDeferral(context, value.fitsToday ?? 0, later)) {
            return null;
          }
          acknowledgeDeferral = true;
        }
    }
  }
  BulkDownloadsResult<StartBulkOutcome> result = await repository.start(
    baseUrl: baseUrl,
    source: source,
    acknowledgeDeferral: acknowledgeDeferral,
  );
  if (!acknowledgeDeferral &&
      result is BulkDownloadsFailure<StartBulkOutcome> &&
      result.code == BulkDownloadsErrorCode.deferralNotAcknowledged &&
      result.deferral != null) {
    final BulkDeferral deferral = result.deferral!;
    if (!context.mounted ||
        !await _confirmDeferral(context, deferral.fitsToday, deferral.later)) {
      return null;
    }
    result = await repository.start(
      baseUrl: baseUrl,
      source: source,
      acknowledgeDeferral: true,
    );
  }
  switch (result) {
    case BulkDownloadsSuccess(:final value):
      toast.show(switch (value) {
        BulkCreated() || BulkJoined() => AppStrings.downloadAllRequested,
        BulkNothingMissing() => AppStrings.downloadAllNothingMissing,
      });
      switch (value) {
        case BulkCreated(:final bulk) || BulkJoined(:final bulk):
          _adoptExternalBulk(ref, source, bulk);
        case BulkNothingMissing():
      }
    case BulkDownloadsFailure(:final code):
      toast.show(_failureMessage(code));
  }
  await _refreshList(ref, source);
  return result;
}

/// Aviso del tope diario (D-219) con la hoja de confirmación de la app: en
/// móvil hoja inferior con "Cancel", en escritorio el modal, que trae el suyo.
Future<bool> _confirmDeferral(
  BuildContext context,
  int fitsToday,
  int later,
) async {
  final bool? confirmed = await showMeloraSheet<bool>(
    context: context,
    title: AppStrings.bulkDeferralTitle,
    subtitle: AppStrings.bulkDeferralMessage(fitsToday, later),
    cancelOnMobile: true,
    children: <Widget>[
      PrimaryButton(
        label: AppStrings.bulkDeferralConfirm,
        size: ButtonSize.medium,
        shell: MeloraShell.mobile,
        onPressed: () => Navigator.of(context, rootNavigator: true).pop(true),
      ),
    ],
  );
  return confirmed ?? false;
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
    case BulkDownloadsSuccess(:final value):
      toast.show(AppStrings.downloadCancelled);
      _adoptExternalBulk(ref, source, value);
    case BulkDownloadsFailure(:final code):
      toast.show(_failureMessage(code));
  }
  await _refreshList(ref, source);
}

/// La página externa no se vuelve a pedir, así que su lote se toma de la
/// respuesta de crear o cancelar.
void _adoptExternalBulk(WidgetRef ref, BulkSource source, BulkSummary bulk) {
  if (source.kind == BulkSourceKind.externalAlbum) {
    ref.read(externalAlbumBulkProvider(source.id).notifier).adopt(bulk);
  }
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
      return ref.read(likedSongsControllerProvider.notifier).reload();
    case BulkSourceKind.externalAlbum:
    // La página del proveedor no se vuelve a pedir (gasta cupo): el lote se
    // adopta de la respuesta de crear o cancelar y se sondea aparte.
    case BulkSourceKind.unknown:
      return Future<void>.value();
  }
}
