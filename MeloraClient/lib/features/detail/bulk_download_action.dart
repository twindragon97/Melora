/// "Download all" / "Cancel download" de una lista contra el servidor real
/// (M14 C4a, `m14-download-all.md` §5). Un solo sitio para las dos pantallas:
/// el hero móvil y el de escritorio pintan el mismo [BulkDownloadButton].
///
/// Cubre playlist, álbum del catálogo, Liked y álbum externo (C4b).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/bulk_downloads_repository.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/external_album_bulk.dart';
import '../../state/download_sync_store.dart';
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
/// lote propio no exige permiso, el servidor decide); si no, solo cuando el
/// servidor declara `supports_bulk_download`, hay fuente, hay algo que pedir y
/// `downloads.request` (como las acciones de fila). Artista y género no llevan
/// botón (`m14-download-all.md` §5): no tienen fuente.
bool showsBulkDownloadButton(WidgetRef ref, TrackList list) {
  if (list.hasActiveBulk) {
    return true;
  }
  if (!list.supportsBulkDownload || list.bulkSource == null) {
    return false;
  }
  final bool canRequest = ref
      .watch(sessionControllerProvider)
      .permissions
      .contains(Permission.downloadsRequest);
  return canRequest && hasSomethingToDownload(list);
}

/// El botón de cabecera: "Cancel download" con un lote activo (D-218), si no
/// "Download all". Los llamadores lo montan solo si [showsBulkDownloadButton].
///
/// Mientras una petición está en vuelo el botón queda deshabilitado: un doble
/// toque mandaba dos inicios (o dos cancelaciones, con la segunda en error).
class BulkDownloadButton extends ConsumerStatefulWidget {
  const BulkDownloadButton({required this.list, super.key});

  final TrackList list;

  @override
  ConsumerState<BulkDownloadButton> createState() => _BulkDownloadButtonState();
}

class _BulkDownloadButtonState extends ConsumerState<BulkDownloadButton> {
  bool _inFlight = false;

  Future<void> _run(Future<void> Function() action) async {
    setState(() => _inFlight = true);
    try {
      await action();
    } finally {
      if (mounted) {
        setState(() => _inFlight = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final TrackList list = widget.list;
    if (list.hasActiveBulk) {
      return HeroSquareButton(
        icon: Icons.close_rounded,
        tooltip: AppStrings.albumCancelDownload,
        onPressed: _inFlight
            ? null
            : () => _run(() => cancelBulkDownload(context, ref, list)),
      );
    }
    return HeroSquareButton(
      icon: Icons.download_rounded,
      tooltip: AppStrings.albumDownloadAll,
      onPressed: _inFlight
          ? null
          : () => _run(() => startBulkDownload(context, ref, list)),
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
/// Devuelve `null` si no se pidió nada (sin fuente, aviso cancelado o imposible
/// de enseñar por contexto desmontado, o sesión cambiada mientras el servidor
/// contestaba). Salir de la pantalla no impide el aviso ni el refresco, solo el
/// diálogo. Si el `preview` falla, el fallo, tras su toast.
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
  final MeloraShell shell = ref.read(meloraShellProvider);
  // La respuesta es del usuario que pulsó: si la sesión cambia mientras el
  // servidor contesta, ni se avisa ni se adopta el lote (mismo patrón que
  // `requestRealDownload`).
  // `ref` deja de ser válido al desmontarse el botón; el contenedor no. Tras un
  // `await` solo se lee por él (salir de la pantalla no anula la petición).
  final ProviderContainer container = ProviderScope.containerOf(
    context,
    listen: false,
  );
  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  bool userChanged() =>
      container.read(sessionControllerProvider).user?.id != requesterId;
  bool acknowledgeDeferral = false;
  if (source.kind == BulkSourceKind.externalAlbum) {
    final BulkDownloadsResult<BulkPreview> preview = await repository.preview(
      baseUrl: baseUrl,
      source: source,
    );
    if (userChanged()) {
      return null;
    }
    switch (preview) {
      case BulkDownloadsFailure(:final code):
        toast.show(_failureMessage(code));
        return BulkDownloadsFailure<StartBulkOutcome>(code);
      case BulkDownloadsSuccess(:final value):
        final int later = value.later ?? 0;
        if (!value.wouldJoin && later > 0) {
          if (!context.mounted ||
              !await _confirmDeferral(
                context,
                shell,
                value.fitsToday ?? 0,
                later,
              ) ||
              userChanged()) {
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
  if (userChanged()) {
    return null;
  }
  if (!acknowledgeDeferral &&
      result is BulkDownloadsFailure<StartBulkOutcome> &&
      result.code == BulkDownloadsErrorCode.deferralNotAcknowledged &&
      result.deferral != null) {
    final BulkDeferral deferral = result.deferral!;
    if (!context.mounted ||
        !await _confirmDeferral(
          context,
          shell,
          deferral.fitsToday,
          deferral.later,
        ) ||
        userChanged()) {
      return null;
    }
    result = await repository.start(
      baseUrl: baseUrl,
      source: source,
      acknowledgeDeferral: true,
    );
    if (userChanged()) {
      return null;
    }
  }
  switch (result) {
    case BulkDownloadsSuccess(:final value):
      toast.show(switch (value) {
        BulkCreated() || BulkJoined() => AppStrings.downloadAllRequested,
        BulkNothingMissing() => AppStrings.downloadAllNothingMissing,
      });
      switch (value) {
        case BulkCreated(:final bulk) || BulkJoined(:final bulk):
          _raiseBulksFloor(container, bulk, alsoRows: false);
          _adoptExternalBulk(container, source, bulk);
        case BulkNothingMissing():
      }
    case BulkDownloadsFailure(:final code):
      toast.show(_failureMessage(code));
  }
  await _refreshList(container, source);
  return result;
}

/// Aviso del tope diario (D-219) con la hoja de confirmación de la app: en
/// móvil hoja inferior con "Cancel", en escritorio el modal, que trae el suyo.
Future<bool> _confirmDeferral(
  BuildContext context,
  MeloraShell shell,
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
        shell: shell,
        onPressed: () => Navigator.of(context, rootNavigator: true).pop(true),
      ),
    ],
  );
  return confirmed ?? false;
}

/// Cancela el lote activo de [list] y refresca la lista. Si la sesión cambia
/// mientras el servidor contesta, no avisa ni adopta nada.
Future<void> cancelBulkDownload(
  BuildContext context,
  WidgetRef ref,
  TrackList list,
) async {
  final ActiveBulk? active = list.activeBulk;
  final BulkSource? source = list.bulkSource;
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (active == null || source == null || baseUrl == null) {
    return;
  }
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  final ProviderContainer container = ProviderScope.containerOf(
    context,
    listen: false,
  );
  final BulkDownloadsResult<BulkSummary> result = await ref
      .read(bulkDownloadsRepositoryProvider)
      .cancel(baseUrl: baseUrl, bulkId: active.id);
  // Salir de la pantalla no invalida el resultado: el lote ya se canceló en el
  // servidor y la lista debe enterarse. Solo cuenta el cambio de usuario.
  if (container.read(sessionControllerProvider).user?.id != requesterId) {
    return;
  }
  switch (result) {
    case BulkDownloadsSuccess(:final value):
      toast.show(AppStrings.downloadCancelled);
      _raiseBulksFloor(container, value, alsoRows: true);
      _adoptExternalBulk(container, source, value);
    case BulkDownloadsFailure(:final code):
      toast.show(_failureMessage(code));
  }
  await _refreshList(container, source);
}

/// Sube el suelo de lotes del almacén con la respuesta, antes de la relectura:
/// un `changed` anterior del canal no deshace el lote recién creado o cancelado
/// (M19 C4i2). Un servidor sin `version` lo deja como estaba. [alsoRows] sube
/// también el de filas: cancelar un lote retira las solicitudes del usuario en
/// sus jobs, y una lectura de filas anterior las resucitaría (M19 C4j).
void _raiseBulksFloor(
  ProviderContainer container,
  BulkSummary bulk, {
  required bool alsoRows,
}) {
  final Map<String, Object?>? wire = bulk.wire;
  container
      .read(downloadSyncStoreProvider.notifier)
      .applyActionResponse(
        version: bulk.version,
        rows: alsoRows,
        bulks: wire == null ? const <Map<String, Object?>>[] : [wire],
      );
}

/// La página externa no se vuelve a pedir, así que su lote se toma de la
/// respuesta de crear o cancelar.
void _adoptExternalBulk(
  ProviderContainer container,
  BulkSource source,
  BulkSummary bulk,
) {
  // Con la pantalla ya cerrada no hay quien lo lea: crearlo solo para que se
  // destruya al instante no sirve de nada.
  if (source.kind == BulkSourceKind.externalAlbum &&
      container.exists(externalAlbumBulkProvider(source.id))) {
    container.read(externalAlbumBulkProvider(source.id).notifier).adopt(bulk);
  }
}

String _failureMessage(BulkDownloadsErrorCode code) => switch (code) {
  BulkDownloadsErrorCode.network => AppStrings.downloadRequestFailed,
  BulkDownloadsErrorCode.rateLimited => AppStrings.downloadQuotaExceeded,
  _ => AppStrings.downloadRequestInvalid,
};

/// Vuelve a pedir la lista a su controlador. Un 404 también la refresca: la
/// pantalla se entera de que la lista ya no existe.
Future<void> _refreshList(ProviderContainer container, BulkSource source) {
  switch (source.kind) {
    case BulkSourceKind.playlist:
      return container
          .read(playlistsControllerProvider.notifier)
          .openDetail(source.id);
    case BulkSourceKind.album:
      // `loadAlbum` escribe en un hueco compartido que la pantalla pinta sin
      // mirar su id: con otro álbum abierto mientras tanto, recargar este lo
      // sustituiría. Al abrir el álbum ya se pide de nuevo.
      // Se compara con el último álbum pedido y no con el pintado: mientras
      // carga otro álbum, el hueco aún guarda el anterior.
      final ServerCatalogController catalog = container.read(
        serverCatalogControllerProvider.notifier,
      );
      if (catalog.requestedAlbumId != source.id) {
        return Future<void>.value();
      }
      return catalog.loadAlbum(source.id);
    case BulkSourceKind.liked:
      return container.read(likedSongsControllerProvider.notifier).reload();
    case BulkSourceKind.externalAlbum:
    // La página del proveedor no se vuelve a pedir (gasta cupo): el lote se
    // adopta de la respuesta de crear o cancelar y se sondea aparte.
    case BulkSourceKind.unknown:
      return Future<void>.value();
  }
}
