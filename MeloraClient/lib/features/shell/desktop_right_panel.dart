/// Panel derecho del shell de escritorio (D:L665-760): chasis con las
/// pestañas "Now playing" y "Queue". El contenido de cada pestaña vive en su
/// propio fichero:
/// - `desktop_now_playing_panel.dart`
/// - `desktop_queue_panel.dart`
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../ui/hoverable.dart';
import '../../ui/accessible_label.dart';
import '../../ui/strings/app_strings.dart';
import 'desktop_now_playing_panel.dart';
import 'desktop_queue_panel.dart';
import 'desktop_shell.dart' show DesktopRightPanelTab;

class DesktopRightPanel extends StatelessWidget {
  const DesktopRightPanel({
    required this.activeTab,
    required this.onTabChanged,
    required this.onCollapse,
    super.key,
  });

  final DesktopRightPanelTab activeTab;
  final ValueChanged<DesktopRightPanelTab> onTabChanged;
  final VoidCallback onCollapse;

  @override
  Widget build(BuildContext context) {
    Widget tab(DesktopRightPanelTab value, String label) => Expanded(
      child: Hoverable(
        onTap: () => onTabChanged(value),
        builder: (bool hovered) => Container(
          height: 34,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: activeTab == value
                ? AppColors.interactiveFillHighlight
                : hovered
                ? AppColors.interactiveFillSubtle
                : null,
            borderRadius: BorderRadius.circular(9),
          ),
          child: Text(
            label,
            style: AppTypography.buttonSmall.copyWith(
              fontSize: 12,
              color: activeTab == value
                  ? AppColors.textPrimary
                  : AppColors.textMuted,
            ),
          ),
        ),
      ),
    );

    return Container(
      width: AppSpacing.rightPanelWidth,
      decoration: const BoxDecoration(
        color: AppColors.desktopChrome,
        border: Border(left: BorderSide(color: AppColors.chromeDivider)),
      ),
      child: Column(
        children: <Widget>[
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
            child: Row(
              children: <Widget>[
                tab(
                  DesktopRightPanelTab.nowPlaying,
                  AppStrings.queueNowPlaying,
                ),
                const SizedBox(width: 4),
                tab(DesktopRightPanelTab.queue, AppStrings.playerQueue),
                const SizedBox(width: 4),
                AccessibleLabel(
                  label: AppStrings.desktopHidePanel,
                  child: Hoverable(
                    onTap: onCollapse,
                    builder: (bool hovered) => Container(
                      width: 34,
                      height: 34,
                      decoration: BoxDecoration(
                        color: hovered
                            ? AppColors.interactiveFillHighlight
                            : AppColors.interactiveFillFaint,
                        borderRadius: BorderRadius.circular(9),
                      ),
                      child: const Icon(
                        Icons.chevron_right_rounded,
                        size: 18,
                        color: AppColors.textFaint,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          Expanded(
            child: activeTab == DesktopRightPanelTab.nowPlaying
                ? const DesktopNowPlayingPanel()
                : const DesktopQueuePanel(),
          ),
        ],
      ),
    );
  }
}
