/// Anatomía común de las subvistas de perfil, ajustes y administración del
/// prototipo móvil (M:L522-618): "‹" y título, insignia de administración,
/// texto de entrada, y debajo las piezas que cada subvista necesite —tarjeta
/// de avatar, rejilla de cifras, barra de disco, grupos de filas— con el botón
/// de acción al final.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';

class SubPage extends ConsumerWidget {
  const SubPage({
    required this.title,
    required this.children,
    this.lead,
    this.isAdmin = false,
    this.largeTitle = false,
    this.gap = 20,
    this.desktopHeaderAction,
    this.desktopBreadcrumb,
    this.onRefresh,
    super.key,
  });

  /// Miga sobre el título en escritorio (`.crumb` de M24b D03+). En móvil no se
  /// usa: el «‹» ya vuelve a la pantalla anterior.
  final Widget? desktopBreadcrumb;

  final String title;

  /// Tirar para refrescar (solo móvil). El `ListView` pasa a admitir el gesto
  /// aunque el contenido quepa en la pantalla.
  final Future<void> Function()? onRefresh;

  /// Botón a la derecha del título en escritorio (`.hdr` de D01). En móvil no
  /// se usa: la acción va al final de [children].
  final Widget? desktopHeaderAction;
  final String? lead;

  /// Insignia ámbar "Admin" bajo el título (M:L527-531).
  final bool isAdmin;

  /// Título de 23 px, el de Ajustes y Last.fm; las subvistas usan 21 px.
  final bool largeTitle;

  final double gap;
  final List<Widget> children;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Escritorio: columna central acotada como la de Ajustes y título de
    // 28 px sin botón atrás, que en escritorio vive en la barra de título.
    if (ref.watch(meloraShellProvider) == MeloraShell.desktop) {
      final Text desktopTitle = Text(
        title,
        style: AppTypography.desktopPageTitle.copyWith(
          fontSize: 28,
          letterSpacing: -1,
        ),
      );
      final Widget titleRow = desktopHeaderAction == null
          ? desktopTitle
          : Row(
              children: <Widget>[
                Expanded(child: desktopTitle),
                desktopHeaderAction!,
              ],
            );
      final List<Widget> desktopBlocks = <Widget>[
        // `.crumb` de la maqueta: pegada al título, no a la separación común.
        if (desktopBreadcrumb == null)
          titleRow
        else
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              desktopBreadcrumb!,
              const SizedBox(height: 10),
              titleRow,
            ],
          ),
        if (isAdmin)
          const Align(alignment: Alignment.centerLeft, child: AdminBadge()),
        if (lead != null) Text(lead!, style: AppTypography.body),
        ...children,
      ];
      return DesktopColumnPage(
        children: <Widget>[
          for (int i = 0; i < desktopBlocks.length; i++) ...<Widget>[
            if (i != 0) SizedBox(height: gap + 4),
            desktopBlocks[i],
          ],
        ],
      );
    }
    final List<Widget> blocks = <Widget>[
      PageHeader(title: title, small: !largeTitle),
      if (isAdmin)
        const Align(alignment: Alignment.centerLeft, child: AdminBadge()),
      if (lead != null) Text(lead!, style: AppTypography.body),
      ...children,
    ];

    final Future<void> Function()? refresh = onRefresh;
    final Widget list = ListView(
      physics: refresh == null ? null : const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(
        pageSideGap,
        pageTopGap,
        pageSideGap,
        pageBottomGap,
      ),
      children: <Widget>[
        for (int i = 0; i < blocks.length; i++) ...<Widget>[
          if (i != 0) SizedBox(height: gap),
          blocks[i],
        ],
      ],
    );

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: refresh == null
            ? list
            : RefreshIndicator(onRefresh: refresh, child: list),
      ),
    );
  }
}

/// Insignia "ADMIN" con punto ámbar (M:L489-491).
class AdminBadge extends StatelessWidget {
  const AdminBadge({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.warning, 0.16),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 5,
            height: 5,
            decoration: const BoxDecoration(
              color: AppColors.warningLight,
              shape: BoxShape.circle,
            ),
          ),
          const SizedBox(width: 6),
          Text(
            AppStrings.adminBadge.toUpperCase(),
            style: AppTypography.badge.copyWith(
              fontSize: 10,
              letterSpacing: 1.1,
              color: AppColors.warningLight,
            ),
          ),
        ],
      ),
    );
  }
}

/// Una cifra de la rejilla de dos columnas (M:L549-556).
class SubPageStat {
  const SubPageStat({
    required this.label,
    required this.value,
    this.color = AppColors.textPrimary,
  });

  final String label;
  final String value;
  final Color color;
}

class SubPageStats extends StatelessWidget {
  const SubPageStats({required this.stats, super.key});

  final List<SubPageStat> stats;

  @override
  Widget build(BuildContext context) {
    final List<Widget> tiles = <Widget>[
      for (final SubPageStat stat in stats) _StatTile(stat: stat),
    ];
    return Column(
      children: <Widget>[
        for (int row = 0; row < tiles.length; row += 2) ...<Widget>[
          if (row != 0) const SizedBox(height: 10),
          Row(
            children: <Widget>[
              Expanded(child: tiles[row]),
              const SizedBox(width: 10),
              Expanded(
                child: row + 1 < tiles.length
                    ? tiles[row + 1]
                    : const SizedBox.shrink(),
              ),
            ],
          ),
        ],
      ],
    );
  }
}

class _StatTile extends StatelessWidget {
  const _StatTile({required this.stat});

  final SubPageStat stat;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            stat.label.toUpperCase(),
            style: AppTypography.fieldLabel.copyWith(
              fontSize: 10,
              letterSpacing: 1.2,
              color: AppColors.textMuted,
            ),
          ),
          const SizedBox(height: 5),
          Text(
            stat.value,
            style: AppTypography.sheetTitle.copyWith(
              fontSize: 20,
              letterSpacing: -0.5,
              color: stat.color,
            ),
          ),
        ],
      ),
    );
  }
}

/// Un tramo de la barra de disco.
class StorageBarPart {
  const StorageBarPart({
    required this.fraction,
    required this.color,
    required this.label,
  });

  final double fraction;
  final Color color;
  final String label;
}

/// Barra de disco con leyenda (M:L559-577).
class StorageBar extends StatelessWidget {
  const StorageBar({
    required this.label,
    required this.meta,
    required this.parts,
    super.key,
  });

  final String label;
  final String meta;
  final List<StorageBarPart> parts;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            crossAxisAlignment: CrossAxisAlignment.baseline,
            textBaseline: TextBaseline.alphabetic,
            children: <Widget>[
              Expanded(child: Text(label, style: AppTypography.cardTitle)),
              Text(
                meta,
                style: AppTypography.chip.copyWith(
                  fontSize: 12,
                  color: AppColors.textMuted,
                ),
              ),
            ],
          ),
          const SizedBox(height: 11),
          ClipRRect(
            borderRadius: BorderRadius.circular(5),
            child: Container(
              height: 8,
              color: const Color(0x17FFFFFF),
              child: Row(
                children: <Widget>[
                  for (final StorageBarPart part in parts)
                    Expanded(
                      flex: (part.fraction * 1000).round(),
                      child: ColoredBox(color: part.color),
                    ),
                  Expanded(
                    flex:
                        1000 -
                        parts.fold<int>(
                          0,
                          (int sum, StorageBarPart part) =>
                              sum + (part.fraction * 1000).round(),
                        ),
                    child: const SizedBox.shrink(),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 11),
          Wrap(
            spacing: 12,
            runSpacing: 6,
            children: <Widget>[
              for (final StorageBarPart part in parts)
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    Container(
                      width: 8,
                      height: 8,
                      decoration: BoxDecoration(
                        color: part.color,
                        borderRadius: BorderRadius.circular(3),
                      ),
                    ),
                    const SizedBox(width: 7),
                    Text(
                      part.label,
                      style: AppTypography.chip.copyWith(
                        fontSize: 11.5,
                        color: AppColors.textSecondary,
                      ),
                    ),
                  ],
                ),
            ],
          ),
        ],
      ),
    );
  }
}

enum SubPageActionStyle {
  /// Degradado de marca: "Invite a user", "Connect Last.fm".
  primary,

  /// Rojo sólido: "Sign out everywhere".
  destructive,

  /// Rojo suave con borde: "Sign out" de Ajustes (M:L650).
  destructiveSoft,
}

/// Botón de acción al pie de una subvista: 50 px, radio 15 (M:L615).
class SubPageAction extends StatelessWidget {
  const SubPageAction({
    required this.label,
    required this.onPressed,
    this.style = SubPageActionStyle.primary,
    this.cyan = false,
    super.key,
  });

  final String label;
  final VoidCallback onPressed;
  final SubPageActionStyle style;

  /// Variante cian del degradado (Connect Last.fm).
  final bool cyan;

  @override
  Widget build(BuildContext context) {
    final BoxDecoration decoration = switch (style) {
      SubPageActionStyle.primary => BoxDecoration(
        gradient: cyan ? AppGradients.ctaCyan : AppGradients.cta,
        borderRadius: BorderRadius.circular(15),
      ),
      SubPageActionStyle.destructive => BoxDecoration(
        color: AppColors.error.withValues(alpha: 0.9),
        borderRadius: BorderRadius.circular(15),
      ),
      SubPageActionStyle.destructiveSoft => BoxDecoration(
        color: AppColors.destructiveFill,
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: AppColors.destructiveBorder),
      ),
    };
    return Semantics(
      button: true,
      child: GestureDetector(
        onTap: onPressed,
        child: Container(
          height: 50,
          alignment: Alignment.center,
          decoration: decoration,
          child: Text(
            label,
            style: AppTypography.button.copyWith(
              fontSize: 14,
              color: style == SubPageActionStyle.destructiveSoft
                  ? AppColors.errorLight
                  : Colors.white,
            ),
          ),
        ),
      ),
    );
  }
}
