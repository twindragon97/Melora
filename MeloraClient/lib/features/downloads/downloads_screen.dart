/// Descargas del móvil, copiada del prototipo (M:L286-321): título, píldora
/// "Saved to your server", grupos con rótulo de color y contador, estado vacío
/// y la nota del servidor al pie.
///
/// `D-34`: cada usuario ve **solo sus propias solicitudes**. La cola real del
/// servidor es global, pero aquí no aparece quién más ha pedido una canción ni
/// cuántos la esperan; esa vista, con atribución, vive en Administración y
/// exige permiso (`D-45`).
///
/// Los grupos siguen el modelo de `D-82`. El prototipo tenía tres —Downloading,
/// Queued, Failed—; se añaden Matching y Needs your pick, que el prototipo no
/// modelaba, y se mantienen **separados** Failed y Needs your pick porque son
/// problemas distintos con acciones distintas. Lo terminado sale de la lista,
/// igual que en el prototipo: un toast lo anuncia y la pista ya está en su
/// sitio.
library;

import 'dart:ui' show PathMetric;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/download.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/error_state.dart';
import '../../ui/loading_state.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';

/// Grupos, en el orden del recorrido de una descarga.
const List<Availability> _groupOrder = <Availability>[
  Availability.downloading,
  Availability.matching,
  Availability.queued,
  Availability.needsPick,
  Availability.failed,
];

class DownloadsScreen extends ConsumerWidget {
  const DownloadsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SectionLoadState loadState = ref
        .watch(uiFlagsControllerProvider)
        .downloadsState;
    final List<TrackListItem> items = loadState == SectionLoadState.empty
        ? const <TrackListItem>[]
        : _myItems(ref);

    final List<Widget> content = switch (loadState) {
      SectionLoadState.loading => const <Widget>[LoadingState(lineCount: 5)],
      SectionLoadState.error => <Widget>[
        ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.homeLoadError,
          shell: MeloraShell.mobile,
          onRetry: () => ref
              .read(uiFlagsControllerProvider.notifier)
              .setDownloadsState(SectionLoadState.normal),
        ),
      ],
      SectionLoadState.empty || SectionLoadState.normal => <Widget>[
        if (items.isEmpty)
          const _Empty()
        else
          for (final Availability availability in _groupOrder)
            if (items.any((TrackListItem i) => i.availability == availability))
              _Group(
                availability: availability,
                items: <TrackListItem>[
                  for (final TrackListItem item in items)
                    if (item.availability == availability) item,
                ],
              ),
        const _ServerNote(),
      ],
    };

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            pageSideGap,
            pageTopGap,
            pageSideGap,
            pageBottomGap,
          ),
          children: <Widget>[
            Text(
              AppStrings.downloadsTitle,
              style: AppTypography.screenTitle(MeloraShell.mobile),
            ),
            const SizedBox(height: 11),
            const Align(alignment: Alignment.centerLeft, child: _ServerChip()),
            for (final Widget widget in content) ...<Widget>[
              const SizedBox(height: 22),
              widget,
            ],
          ],
        ),
      ),
    );
  }

  /// Las pistas que **este** usuario ha pedido, sin repetir: la misma canción
  /// puede tener varias solicitudes (desde dos `Download all`) y es una fila.
  List<TrackListItem> _myItems(WidgetRef ref) {
    final DownloadsState downloads = ref.watch(downloadsControllerProvider);
    final SessionState session = ref.watch(sessionControllerProvider);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    ref.watch(catalogControllerProvider);
    final List<String> trackIds = <String>{
      for (final DownloadRequest request in downloads.requests) request.trackId,
    }.toList();
    return ref
        .read(catalogControllerProvider.notifier)
        .buildTrackListItems(
          trackIds: trackIds,
          viewerUserId: session.user?.id ?? '',
          viewerPermissions: session.permissions.isEmpty
              ? rolePermissions[Role.listener]!
              : session.permissions,
          likedTrackIds: ref.watch(libraryControllerProvider).likedTrackIds,
          nowPlayingTrackId: playback.currentTrackId,
          nowPlayingState: playback.playbackState,
        );
  }
}

/// Píldora azul "Saved to your server, not your phone" (M:L290-293).
class _ServerChip extends StatelessWidget {
  const _ServerChip();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 8),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.blue, 0.1),
        borderRadius: BorderRadius.circular(99),
        border: Border.all(color: AppColors.tint(AppColors.blue, 0.22)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 7,
            height: 7,
            decoration: const BoxDecoration(
              color: AppColors.blueLight,
              shape: BoxShape.circle,
              boxShadow: <BoxShadow>[
                BoxShadow(color: AppColors.blue, blurRadius: 10),
              ],
            ),
          ),
          const SizedBox(width: 9),
          Text(
            AppStrings.savedToServerNotYourDevice(MeloraShell.mobile),
            style: AppTypography.chip.copyWith(
              fontSize: 12,
              color: AppColors.blueLight,
            ),
          ),
        ],
      ),
    );
  }
}

/// Grupo de descargas (M:L305-315): rótulo en mayúsculas del color del estado,
/// contador a la derecha y las filas.
class _Group extends ConsumerWidget {
  const _Group({required this.availability, required this.items});

  final Availability availability;
  final List<TrackListItem> items;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Color color = AppColors.colorForAvailability(availability);
    final String? nowPlaying = ref
        .watch(playbackControllerProvider)
        .currentTrackId;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: <Widget>[
            Expanded(
              child: Text(
                AppStrings.availabilityLabel(
                  availability,
                  MeloraShell.mobile,
                ).toUpperCase(),
                style: AppTypography.stateOverline.copyWith(color: color),
              ),
            ),
            Text(
              '${items.length}',
              style: AppTypography.chip.copyWith(
                fontSize: 12,
                color: AppColors.textFaint,
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        for (int i = 0; i < items.length; i++)
          TrackRow(
            item: items[i],
            isNowPlaying: items[i].track.id == nowPlaying,
            queuePosition: availability == Availability.queued ? i + 1 : null,
            onAction: (TrackAction action) =>
                handleTrackAction(context, ref, items[i], action),
            onLongPress: () => showTrackActionSheet(context, ref, items[i]),
          ),
      ],
    );
  }
}

/// Estado vacío de Descargas (M:L295-304): cuadrado de 104 px con degradado y
/// un cuadrado discontinuo dentro, título, explicación y "Find music".
class _Empty extends StatelessWidget {
  const _Empty();

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 34),
      child: Column(
        children: <Widget>[
          Container(
            width: 104,
            height: 104,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: AppGradients.emptyDownloads,
              borderRadius: BorderRadius.circular(30),
            ),
            child: const CustomPaint(
              size: Size(42, 42),
              painter: _DashedSquarePainter(),
            ),
          ),
          const SizedBox(height: 13),
          const Text(
            AppStrings.downloadsEmpty,
            style: AppTypography.sheetTitle,
          ),
          const SizedBox(height: 13),
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 250),
            child: const Text(
              AppStrings.downloadsEmptySub,
              textAlign: TextAlign.center,
              style: AppTypography.body,
            ),
          ),
          const SizedBox(height: 19),
          PrimaryButton(
            label: AppStrings.downloadsFindMusic,
            size: ButtonSize.pill,
            cyan: true,
            shell: MeloraShell.mobile,
            onPressed: () => context.go(Routes.search),
          ),
        ],
      ),
    );
  }
}

/// Cuadrado de 42 px con borde discontinuo de 2 px y radio 14 (M:L298).
class _DashedSquarePainter extends CustomPainter {
  const _DashedSquarePainter();

  @override
  void paint(Canvas canvas, Size size) {
    final Paint paint = Paint()
      ..color = const Color(0x4DFFFFFF)
      ..strokeWidth = 2
      ..style = PaintingStyle.stroke;
    final Path path = Path()
      ..addRRect(
        RRect.fromRectAndRadius(Offset.zero & size, const Radius.circular(14)),
      );
    for (final PathMetric metric in path.computeMetrics()) {
      double distance = 0;
      while (distance < metric.length) {
        canvas.drawPath(metric.extractPath(distance, distance + 5), paint);
        distance += 9;
      }
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}

/// Nota del servidor al pie (M:L316-319).
class _ServerNote extends StatelessWidget {
  const _ServerNote();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(15),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            AppStrings.downloadsServerNote,
            style: AppTypography.cardTitle.copyWith(height: 1.2),
          ),
          const SizedBox(height: 7),
          const Text(
            AppStrings.downloadsServerNoteSub,
            style: AppTypography.caption,
          ),
        ],
      ),
    );
  }
}
