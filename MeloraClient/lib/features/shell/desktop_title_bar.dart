/// Barra de título del shell de escritorio (D:L28-58): navegación de
/// historial, caja de búsqueda, píldora de descargas activas y avatar.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../state/recent_searches_controller.dart';
import '../../state/search_query_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/hoverable.dart';
import '../../ui/private_session_lock.dart';
import '../../ui/accessible_label.dart';
import '../../ui/strings/app_strings.dart';
import 'desktop_shell.dart'
    show activeDesktopDownloadsCount, desktopTitleBarHeight;

class DesktopTitleBar extends ConsumerWidget {
  const DesktopTitleBar({
    required this.canGoBack,
    required this.canGoForward,
    required this.onBack,
    required this.onForward,
    required this.isOnSearch,
    required this.searchFocusNode,
    required this.searchController,
    required this.onSearchTap,
    super.key,
  });

  final bool canGoBack;
  final bool canGoForward;
  final VoidCallback onBack;
  final VoidCallback onForward;
  final bool isOnSearch;
  final FocusNode searchFocusNode;
  final TextEditingController searchController;
  final VoidCallback onSearchTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final String name = session.user?.displayName ?? '';

    return Container(
      height: desktopTitleBarHeight,
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(bottom: BorderSide(color: AppColors.chromeDivider)),
      ),
      child: Row(
        children: <Widget>[
          _HistoryButton(
            icon: Icons.chevron_left_rounded,
            tooltip: AppStrings.desktopBack,
            onTap: canGoBack ? onBack : null,
          ),
          const SizedBox(width: 6),
          _HistoryButton(
            icon: Icons.chevron_right_rounded,
            tooltip: AppStrings.desktopForward,
            onTap: canGoForward ? onForward : null,
          ),
          const SizedBox(width: 16),
          // Expanded + Align en vez de Flexible + Spacer: con dos flex, el hueco
          // que la caja no usa de su mitad se perdía a la derecha del avatar.
          Expanded(
            child: Align(
              alignment: Alignment.centerLeft,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 520),
                child: _SearchBox(
                  focusNode: searchFocusNode,
                  controller: searchController,
                  isActive: isOnSearch,
                  onTap: onSearchTap,
                ),
              ),
            ),
          ),
          const SizedBox(width: 16),
          _DownloadsChip(count: activeDesktopDownloadsCount(ref)),
          const SizedBox(width: 8),
          AccessibleLabel(
            label: AppStrings.navSettings,
            child: GestureDetector(
              onTap: () => context.go(Routes.settings),
              child: MouseRegion(
                cursor: SystemMouseCursors.click,
                child: PrivateSessionLock(
                  size: 14,
                  child: Container(
                    width: 32,
                    height: 32,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      gradient: AppGradients.avatarProfile,
                    ),
                    child: Text(
                      name.isEmpty ? '' : name[0].toUpperCase(),
                      style: AppTypography.coverInitials.copyWith(
                        fontSize: 12.5,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _HistoryButton extends StatelessWidget {
  const _HistoryButton({
    required this.icon,
    required this.tooltip,
    required this.onTap,
  });

  final IconData icon;
  final String tooltip;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return AccessibleLabel(
      label: tooltip,
      child: Hoverable(
        onTap: onTap,
        builder: (bool hovered) => Container(
          width: 30,
          height: 30,
          decoration: BoxDecoration(
            color: hovered && onTap != null
                ? AppColors.interactiveFillHover
                : AppColors.interactiveFillFaint,
            borderRadius: BorderRadius.circular(9),
          ),
          child: Icon(
            icon,
            size: 18,
            color: onTap == null
                ? AppColors.textDisabled
                : AppColors.textSecondary,
          ),
        ),
      ),
    );
  }
}

/// Caja de búsqueda de la barra de título (D:L37-44): borde azul cuando se
/// está en Search, anillo azul, botón para limpiar y el atajo Ctrl K.
class _SearchBox extends ConsumerWidget {
  const _SearchBox({
    required this.focusNode,
    required this.controller,
    required this.isActive,
    required this.onTap,
  });

  final FocusNode focusNode;
  final TextEditingController controller;
  final bool isActive;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool hasText = ref.watch(searchQueryControllerProvider).isNotEmpty;

    return Container(
      height: 36,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: isActive
              ? AppColors.tint(AppColors.blue, 0.45)
              : AppColors.cardBorder,
        ),
      ),
      child: Row(
        children: <Widget>[
          Container(
            width: 13,
            height: 13,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: AppColors.blueLight, width: 2),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: TextField(
              focusNode: focusNode,
              controller: controller,
              onTap: onTap,
              onChanged: (String value) =>
                  ref.read(searchQueryControllerProvider.notifier).set(value),
              onSubmitted: (_) => ref
                  .read(recentSearchesControllerProvider.notifier)
                  .submitCurrentSearch(),
              cursorColor: AppColors.blue,
              style: AppTypography.body.copyWith(
                fontSize: 13.5,
                fontWeight: FontWeight.w500,
                color: AppColors.textPrimary,
              ),
              decoration: InputDecoration(
                isCollapsed: true,
                border: InputBorder.none,
                hintText: AppStrings.desktopSearchHint,
                hintStyle: AppTypography.body.copyWith(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w500,
                  color: AppColors.textFaint,
                ),
              ),
            ),
          ),
          if (hasText) ...<Widget>[
            const SizedBox(width: 8),
            AccessibleLabel(
              label: AppStrings.desktopClearSearch,
              child: Hoverable(
                onTap: () =>
                    ref.read(searchQueryControllerProvider.notifier).clear(),
                builder: (bool hovered) => Container(
                  width: 22,
                  height: 22,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: hovered
                        ? AppColors.interactiveFillIntense
                        : AppColors.interactiveFillHighlight,
                  ),
                  child: const Icon(
                    Icons.close_rounded,
                    size: 12,
                    color: AppColors.textSecondary,
                  ),
                ),
              ),
            ),
          ],
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
            decoration: BoxDecoration(
              color: AppColors.ghostFill,
              borderRadius: BorderRadius.circular(6),
            ),
            child: Text(
              AppStrings.desktopSearchShortcut,
              style: AppTypography.badge.copyWith(
                fontSize: 10.5,
                letterSpacing: 0,
                color: AppColors.textFaint,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Píldora azul "3 · downloads" de la barra de título (D:L49-51).
class _DownloadsChip extends StatelessWidget {
  const _DownloadsChip({required this.count});

  final int count;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: () => context.go(Routes.downloads),
      builder: (bool hovered) => Container(
        height: 32,
        padding: const EdgeInsets.symmetric(horizontal: 12),
        decoration: BoxDecoration(
          color: AppColors.tint(AppColors.blue, hovered ? 0.2 : 0.12),
          borderRadius: BorderRadius.circular(99),
          border: Border.all(color: AppColors.tint(AppColors.blue, 0.28)),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: 6,
              height: 6,
              decoration: const BoxDecoration(
                color: AppColors.blueLight,
                shape: BoxShape.circle,
              ),
            ),
            const SizedBox(width: 8),
            Text(
              AppStrings.desktopDownloadsChip(count),
              style: AppTypography.chip.copyWith(
                fontSize: 11.5,
                fontWeight: FontWeight.w700,
                color: AppColors.blueLight,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
