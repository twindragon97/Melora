/// Bloque «About» de la página externa de un artista (M10 v2 C6): la
/// descripción del proveedor en texto plano, recortada a tres líneas. «More» /
/// «Less» sólo aparece si el texto de verdad desborda a ese ancho, medido con
/// `TextPainter` y no por número de caracteres.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../common/desktop_page.dart';
import '../common/page_layout.dart';

const int _collapsedLines = 3;

class ExternalArtistAbout extends ConsumerStatefulWidget {
  const ExternalArtistAbout({required this.description, super.key});

  final String description;

  @override
  ConsumerState<ExternalArtistAbout> createState() =>
      _ExternalArtistAboutState();
}

class _ExternalArtistAboutState extends ConsumerState<ExternalArtistAbout> {
  bool _isExpanded = false;

  /// Mide con el mismo estilo y dirección que acabará pintando `Text`
  /// (estilo por defecto del contexto + `AppTypography.body`).
  bool _overflows(BuildContext context, String text, double maxWidth) {
    final TextPainter painter = TextPainter(
      text: TextSpan(
        text: text,
        style: DefaultTextStyle.of(context).style.merge(AppTypography.body),
      ),
      textDirection: Directionality.of(context),
      textScaler: MediaQuery.textScalerOf(context),
      maxLines: _collapsedLines,
    )..layout(maxWidth: maxWidth);
    final bool didExceed = painter.didExceedMaxLines;
    painter.dispose();
    return didExceed;
  }

  @override
  Widget build(BuildContext context) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final Widget body = LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final bool overflows = _overflows(
          context,
          widget.description,
          constraints.maxWidth,
        );
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Text(
              widget.description,
              style: AppTypography.body,
              maxLines: _isExpanded ? null : _collapsedLines,
              overflow: _isExpanded
                  ? TextOverflow.visible
                  : TextOverflow.ellipsis,
            ),
            if (overflows)
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: () => setState(() => _isExpanded = !_isExpanded),
                child: Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    _isExpanded
                        ? AppStrings.artistAboutLess
                        : AppStrings.artistAboutMore,
                    style: AppTypography.chip.copyWith(
                      color: AppColors.textPrimary,
                    ),
                  ),
                ),
              ),
          ],
        );
      },
    );

    if (isDesktop) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          const DesktopSectionTitle(title: AppStrings.artistAbout),
          const SizedBox(height: 10),
          body,
        ],
      );
    }
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const SectionHeader(title: AppStrings.artistAbout),
          const SizedBox(height: 10),
          body,
        ],
      ),
    );
  }
}
