/// «Pause all / Resume all» de Downloads (M15 C3, D-229; U2, D-241). La etiqueta
/// sale de `paused_by_you` del servidor, pero al pulsar cambia al instante con
/// una capa optimista (`pause_all_optimism.dart`) que la respuesta concilia y un
/// fallo revierte con aviso.
library;

import 'dart:async';
import 'dart:ui' show FlutterView;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/download_queue_repository.dart';
import '../../state/download_sync_store.dart';
import '../../state/pause_all_optimism.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/ghost_button.dart';
import '../../ui/strings/app_strings.dart';
import 'download_row_support.dart';

const String _pauseAllKey = 'pause-all';

/// Pausa o reanuda según [isPausedByYou], el valor que el servidor mandó.
Future<void> togglePauseAll(
  BuildContext context, {
  required bool isPausedByYou,
}) async {
  // Nada de `ref` tras un `await`: el widget que tocó puede haberse ido.
  final ProviderContainer container = ProviderScope.containerOf(
    context,
    listen: false,
  );
  final String? baseUrl = container.read(sessionControllerProvider).server?.url;
  final ToastController toast = container.read(
    toastControllerProvider.notifier,
  );
  if (baseUrl == null) {
    toast.show(AppStrings.downloadRequestFailed);
    return;
  }
  final DownloadRowActionsInFlight inFlight = container.read(
    downloadRowActionsInFlightProvider.notifier,
  );
  final int? generation = inFlight.begin(_pauseAllKey);
  if (generation == null) {
    return;
  }
  final String? requesterId = container
      .read(sessionControllerProvider)
      .user
      ?.id;
  final PauseAllOptimismController optimism = container.read(
    pauseAllOptimismProvider.notifier,
  );
  // Antes del `await`: el contexto puede no estar montado cuando conteste.
  final FlutterView view = View.of(context);
  final TextDirection textDirection = Directionality.of(context);
  void notify(String message) {
    toast.show(message);
    // R10: se anuncia sin mover el foco.
    unawaited(SemanticsService.sendAnnouncement(view, message, textDirection));
  }

  // R1/R2: el botón y las filas cambian ya; la respuesta lo concilia.
  optimism.begin(pausedByYou: !isPausedByYou);
  bool succeeded = false;
  try {
    final DownloadQueueRepository repository = container.read(
      downloadQueueRepositoryProvider,
    );
    final PauseResult result = isPausedByYou
        ? await repository.resumeDownloads(baseUrl: baseUrl)
        : await repository.pauseDownloads(baseUrl: baseUrl);
    if (container.read(sessionControllerProvider).user?.id != requesterId) {
      return;
    }
    switch (result) {
      case PauseSuccess(:final response):
        container
            .read(downloadSyncStoreProvider.notifier)
            .applyPauseResponse(
              version: response.version,
              pausedByYou: response.pausedByYou,
            );
        optimism.settle();
        succeeded = true;
        notify(
          isPausedByYou
              ? AppStrings.downloadsResumed
              : AppStrings.downloadsPaused,
        );
      case PauseFailure():
        // R3: se vuelve a como estaba y se dice.
        optimism.clear();
        notify(AppStrings.downloadRequestFailed);
    }
  } finally {
    final bool isSameUser =
        container.read(sessionControllerProvider).user?.id == requesterId;
    // Con otro usuario la capa ya no es de A (el cambio la vació) y puede ser
    // la que B acaba de abrir: limpiarla la borraría y B no tendría plazo.
    if (!succeeded && isSameUser) {
      optimism.clear();
    }
    inFlight.end(_pauseAllKey, generation);
  }
}

/// El botón de la cabecera de Downloads. No se dibuja mientras el servidor no
/// mande `paused_by_you`: un servidor sin pausa no puede pausar.
class PauseAllButton extends ConsumerWidget {
  const PauseAllButton({required this.shell, super.key});

  final MeloraShell shell;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool? isPausedByYou = ref.watch(displayedPausedByYouProvider);
    if (isPausedByYou == null) {
      return const SizedBox.shrink();
    }
    final String label = isPausedByYou
        ? AppStrings.resumeAll
        : AppStrings.pauseAll;
    void onPressed() => togglePauseAll(context, isPausedByYou: isPausedByYou);
    if (shell == MeloraShell.mobile) {
      return GhostButton(label: label, onPressed: onPressed, shell: shell);
    }
    // Desktop: el botón del prototipo, 38 px, radio 10 (D:L353).
    return GestureDetector(
      onTap: onPressed,
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        child: Container(
          height: 38,
          padding: const EdgeInsets.symmetric(horizontal: 15),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: AppColors.tint(Colors.white, 0.06),
            border: Border.all(color: AppColors.tint(Colors.white, 0.1)),
            borderRadius: BorderRadius.circular(10),
          ),
          child: Text(
            label,
            style: AppTypography.buttonSmall.copyWith(
              letterSpacing: 0,
              color: AppColors.textStrong,
            ),
          ),
        ),
      ),
    );
  }
}
