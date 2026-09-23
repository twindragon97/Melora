/// Piezas comunes de las páginas del área principal de escritorio.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';

/// Márgenes de página del prototipo de escritorio (D:L113): 26 arriba, 30 a
/// los lados y 34 abajo.
const EdgeInsets desktopPagePadding = EdgeInsets.fromLTRB(30, 26, 30, 34);

/// Ancho máximo de las páginas que son una columna de filas y tarjetas
/// (Ajustes y todas sus subvistas, administración, Last.fm, importación).
///
/// El prototipo fija 860 px (D:L614), pero lo hace sobre una ventana de
/// 1440, donde esa columna ya ocupa todo el hueco disponible. Maximizada en
/// una pantalla grande, ese tope dejaba un vacío enorme a la derecha, así
/// que la columna crece con la ventana y solo se detiene cuando las filas
/// empezarían a ser incómodas de leer.
const double desktopColumnMaxWidth = 1200;

/// Columna central de ancho acotado, centrada en el hueco sobrante.
class DesktopColumnPage extends StatelessWidget {
  const DesktopColumnPage({
    required this.children,
    this.padding = desktopPagePadding,
    super.key,
  });

  final List<Widget> children;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: padding,
      children: <Widget>[
        Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: desktopColumnMaxWidth),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: children,
            ),
          ),
        ),
      ],
    );
  }
}

/// Página desplazable con sus bloques separados por [gap].
class DesktopPage extends StatelessWidget {
  const DesktopPage({
    required this.children,
    this.gap = 30,
    this.padding = desktopPagePadding,
    super.key,
  });

  final List<Widget> children;
  final double gap;
  final EdgeInsets padding;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: padding,
      children: <Widget>[
        for (int i = 0; i < children.length; i++) ...<Widget>[
          if (i != 0) SizedBox(height: gap),
          children[i],
        ],
      ],
    );
  }
}

/// Título de página: 30 px, 800 (D:L117).
class DesktopPageTitle extends StatelessWidget {
  const DesktopPageTitle({
    required this.title,
    this.kicker,
    this.trailing,
    super.key,
  });

  final String title;

  /// Línea pequeña encima ("Good morning").
  final String? kicker;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.end,
      children: <Widget>[
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              if (kicker != null) ...<Widget>[
                Text(
                  kicker!,
                  style: AppTypography.caption.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 6),
              ],
              Text(title, style: AppTypography.desktopPageTitle),
            ],
          ),
        ),
        if (trailing != null) ...<Widget>[const SizedBox(width: 20), trailing!],
      ],
    );
  }
}

/// Título de sección: 19 px, 700 (D:L136), con texto o acción a la derecha.
class DesktopSectionTitle extends StatelessWidget {
  const DesktopSectionTitle({
    required this.title,
    this.trailingText,
    this.trailing,
    super.key,
  });

  final String title;
  final String? trailingText;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.baseline,
      textBaseline: TextBaseline.alphabetic,
      children: <Widget>[
        Expanded(child: Text(title, style: AppTypography.desktopSectionTitle)),
        if (trailingText != null)
          Text(
            trailingText!,
            style: AppTypography.chip.copyWith(
              fontSize: 12,
              color: AppColors.textFaint,
            ),
          ),
        ?trailing,
      ],
    );
  }
}

/// Rejilla `repeat(auto-fill, minmax(min, 1fr))` de CSS: tantas columnas
/// como quepan de al menos [minTileWidth], todas del mismo ancho.
class DesktopGrid extends StatelessWidget {
  const DesktopGrid({
    required this.minTileWidth,
    required this.children,
    this.gap = 14,
    this.runGap,
    this.maxColumns,
    super.key,
  });

  final double minTileWidth;
  final double gap;

  /// Separación vertical; por defecto la misma que la horizontal.
  final double? runGap;
  final int? maxColumns;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        int columns = ((constraints.maxWidth + gap) / (minTileWidth + gap))
            .floor()
            .clamp(1, 99);
        if (maxColumns != null && columns > maxColumns!) {
          columns = maxColumns!;
        }
        final double tile =
            (constraints.maxWidth - gap * (columns - 1)) / columns;
        return Wrap(
          spacing: gap,
          runSpacing: runGap ?? gap,
          children: <Widget>[
            for (final Widget child in children)
              SizedBox(width: tile, child: child),
          ],
        );
      },
    );
  }
}
