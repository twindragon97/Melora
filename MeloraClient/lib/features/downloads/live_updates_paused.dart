/// Piezas compartidas por las dos pantallas de descargas para el sincronizado
/// en tiempo real (M19 C3b, D-226): avisar de que están a la vista y mostrar
/// «Live updates paused» cuando el canal lleva más de 3 minutos caído.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../state/sync_fallback_policy.dart';
import '../../ui/strings/app_strings.dart';

/// Marca [downloadsVisibleProvider] mientras la pantalla está montada.
///
/// Los dos cambios van en un microtask: un provider no se puede modificar
/// durante el montaje ni el desmontaje del árbol. El notifier se guarda antes
/// porque `ref` no se puede usar en `dispose`.
mixin DownloadsVisibilityReporter<T extends ConsumerStatefulWidget>
    on ConsumerState<T> {
  DownloadsVisibility? _visibility;

  @override
  void initState() {
    super.initState();
    final DownloadsVisibility visibility = ref.read(
      downloadsVisibleProvider.notifier,
    );
    _visibility = visibility;
    Future<void>.microtask(() {
      if (mounted) {
        visibility.setVisible(true);
      }
    });
  }

  @override
  void dispose() {
    final DownloadsVisibility? visibility = _visibility;
    if (visibility != null) {
      Future<void>.microtask(() {
        if (visibility.isAlive) {
          visibility.setVisible(false);
        }
      });
    }
    super.dispose();
  }
}

/// La insignia de Descargas de los shells cuenta como «a la vista»: ambos
/// shells están montados mientras hay sesión, así que el sondeo de respaldo del
/// resumen corre siempre con sesión (la política lo para en segundo plano y sin
/// sesión). Ver [downloadsBadgeShownProvider].
class DownloadsBadgeVisibility extends ConsumerStatefulWidget {
  const DownloadsBadgeVisibility({required this.child, super.key});

  final Widget child;

  @override
  ConsumerState<DownloadsBadgeVisibility> createState() =>
      _DownloadsBadgeVisibilityState();
}

class _DownloadsBadgeVisibilityState
    extends ConsumerState<DownloadsBadgeVisibility> {
  @override
  void initState() {
    super.initState();
    final DownloadsBadgeShown badgeShown = ref.read(
      downloadsBadgeShownProvider.notifier,
    );
    // Un provider no se puede modificar durante el montaje del árbol.
    Future<void>.microtask(() {
      if (mounted && badgeShown.isAlive) {
        badgeShown.markShown();
      }
    });
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

/// Una línea discreta; sin el aviso no ocupa espacio.
class LiveUpdatesPausedNote extends ConsumerWidget {
  const LiveUpdatesPausedNote({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isPaused = ref.watch(
      syncFallbackPolicyProvider.select(
        (SyncFallbackDecision d) => d.showPausedIndicator,
      ),
    );
    if (!isPaused) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Row(
        children: <Widget>[
          Icon(Icons.sync_disabled, size: 14, color: AppColors.textMuted),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              AppStrings.liveUpdatesPaused,
              style: AppTypography.caption,
            ),
          ),
        ],
      ),
    );
  }
}
