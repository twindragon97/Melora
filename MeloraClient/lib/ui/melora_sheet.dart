import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';

/// Hoja inferior del prototipo (M:L827-845): esquinas superiores de 26 px,
/// fondo de superficie con una línea arriba, tirador de 42×4, título de 19 px,
/// explicación y filas en tarjeta. Se cierra tocando fuera.
///
/// La usan la selección de versión ("Needs your pick"), "Add to playlist" y el
/// menú de acciones de una pista (`D-11`).
Future<T?> showMeloraSheet<T>({
  required BuildContext context,
  required String title,
  String? subtitle,
  required List<Widget> children,
}) {
  return showModalBottomSheet<T>(
    context: context,
    // En el navegador raíz para que la hoja quede por encima de la barra de
    // navegación y del mini-player, como en el prototipo. Si se abriera en
    // el navegador de la pestaña, la barra taparía sus últimas filas.
    useRootNavigator: true,
    isScrollControlled: true,
    backgroundColor: Colors.transparent,
    barrierColor: AppColors.sheetScrim,
    builder: (BuildContext sheetContext) {
      return ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(sheetContext).height * 0.78,
        ),
        child: DecoratedBox(
          decoration: const BoxDecoration(
            color: AppColors.surface,
            borderRadius: BorderRadius.vertical(top: Radius.circular(26)),
            border: Border(top: BorderSide(color: Color(0x14FFFFFF))),
          ),
          child: SafeArea(
            top: false,
            child: SingleChildScrollView(
              padding: const EdgeInsets.fromLTRB(20, 14, 20, 28),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Center(
                    child: Container(
                      width: 42,
                      height: 4,
                      decoration: BoxDecoration(
                        color: const Color(0x2EFFFFFF),
                        borderRadius: BorderRadius.circular(3),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),
                  Text(title, style: AppTypography.sheetTitle),
                  if (subtitle != null) ...<Widget>[
                    const SizedBox(height: 6),
                    Text(
                      subtitle,
                      style: AppTypography.body.copyWith(height: 1.5),
                    ),
                  ],
                  const SizedBox(height: 16),
                  ...children,
                ],
              ),
            ),
          ),
        ),
      );
    },
  );
}

/// Cierra la hoja abierta con [showMeloraSheet]. Vive en el navegador raíz,
/// así que un `Navigator.of(context).pop()` con el contexto de la página
/// cerraría la página en vez de la hoja.
void closeMeloraSheet(BuildContext context) =>
    Navigator.of(context, rootNavigator: true).pop();

/// Fila de una hoja (M:L834-841): tarjeta de radio 16 con una portada o icono
/// a la izquierda, título y subtítulo, y una etiqueta a la derecha.
class SheetRow extends StatelessWidget {
  const SheetRow({
    required this.title,
    required this.onTap,
    this.subtitle,
    this.leading,
    this.tag,
    this.tagColor = AppColors.blueLight,
    this.destructive = false,
    super.key,
  });

  final String title;
  final String? subtitle;
  final Widget? leading;
  final String? tag;
  final Color tagColor;
  final bool destructive;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: const Color(0x09FFFFFF),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: const BorderSide(color: AppColors.cardBorder),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
            child: Row(
              children: <Widget>[
                if (leading != null) ...<Widget>[
                  leading!,
                  const SizedBox(width: 13),
                ],
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        title,
                        style: AppTypography.listTitle.copyWith(
                          fontWeight: FontWeight.w700,
                          color: destructive
                              ? AppColors.errorLight
                              : AppColors.textPrimary,
                        ),
                      ),
                      if (subtitle != null) ...<Widget>[
                        const SizedBox(height: 3),
                        Text(subtitle!, style: AppTypography.rowSubtitle),
                      ],
                    ],
                  ),
                ),
                if (tag != null)
                  Text(
                    tag!,
                    style: AppTypography.buttonSmall.copyWith(color: tagColor),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
