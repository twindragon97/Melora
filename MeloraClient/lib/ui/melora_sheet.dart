import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/layout_resolver.dart';
import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'button_size.dart';
import 'ghost_button.dart';
import 'hoverable.dart';
import 'strings/app_strings.dart';

/// Hoja inferior del prototipo (M:L827-845): esquinas superiores de 26 px,
/// fondo de superficie con una línea arriba, tirador de 42×4, título de 19 px,
/// explicación y filas en tarjeta. Se cierra tocando fuera.
///
/// La usan la selección de versión ("Needs your pick"), "Add to playlist" y el
/// menú de acciones de una pista (`D-11`).
///
/// En escritorio no hay hojas inferiores: la misma llamada abre el diálogo
/// centrado del prototipo de escritorio (D:L799-824), con las mismas filas y un
/// botón "Cancel". Así cada flujo (confirmar descarga, añadir a playlist, elegir
/// versión…) sirve en los dos shells sin duplicarse.
Future<T?> showMeloraSheet<T>({
  required BuildContext context,
  required String title,
  String? subtitle,
  required List<Widget> children,
  bool cancelOnMobile = false,
}) {
  final MeloraShell shell = ProviderScope.containerOf(
    context,
    listen: false,
  ).read(meloraShellProvider);
  if (shell == MeloraShell.desktop) {
    // El modal de escritorio trae **siempre** su «Cancel», como el prototipo
    // (D:L824). Los sitios de llamada no deben añadir otro: hacerlo pintaba dos
    // botones iguales, y así salía en la build de Windows.
    return _showDesktopModal<T>(
      context: context,
      title: title,
      subtitle: subtitle,
      children: children,
    );
  }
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
          decoration: BoxDecoration(
            color: AppColors.surface,
            borderRadius: const BorderRadius.vertical(
              top: Radius.circular(26),
            ),
            border: Border(top: BorderSide(color: AppColors.veil(0x14))),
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
                        color: AppColors.veil(0x2E),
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
                  // En movil el prototipo cierra tocando el fondo (M:L828), asi
                  // que no hay boton por defecto. Lo piden las hojas que son
                  // una **confirmacion**: ahi dejar como unica salida tocar
                  // fuera es pedirle al usuario que adivine, y una de ellas
                  // pregunta si borrar una playlist.
                  if (cancelOnMobile) ...<Widget>[
                    const SizedBox(height: 10),
                    GhostButton(
                      label: AppStrings.cancel,
                      size: ButtonSize.medium,
                      shell: MeloraShell.mobile,
                      onPressed: () => closeMeloraSheet(sheetContext),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      );
    },
  );
}

Future<T?> _showDesktopModal<T>({
  required BuildContext context,
  required String title,
  String? subtitle,
  required List<Widget> children,
}) {
  return showDialog<T>(
    context: context,
    useRootNavigator: true,
    // El velo de los diálogos de ESCRITORIO se queda fijo a propósito. Lo
    // cambié por `AppColors.sheetScrim` y lo revertí: habría movido el oscuro
    // del 70 % al 68 % sin respaldo del diseño, porque el export de escritorio
    // no define `--scrim` (el que sí lo define es el de móvil, y es para el
    // fondo de una hoja, no para este diálogo). Anotado en improvements §116 H.
    barrierColor: const Color(0xB304050A),
    builder: (BuildContext dialogContext) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(30),
          child: ConstrainedBox(
            constraints: BoxConstraints(
              maxWidth: 520,
              maxHeight: MediaQuery.sizeOf(dialogContext).height * 0.85,
            ),
            child: Material(
              type: MaterialType.transparency,
              child: Container(
                padding: const EdgeInsets.all(24),
                decoration: BoxDecoration(
                  color: AppColors.surface,
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: AppColors.veil(0x17)),
                  boxShadow: <BoxShadow>[
                    BoxShadow(
                      color: AppColors.modalShadow,
                      blurRadius: 80,
                      offset: const Offset(0, 40),
                      spreadRadius: -30,
                    ),
                  ],
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    Text(
                      title,
                      style: AppTypography.sheetTitle.copyWith(
                        fontSize: 20,
                        letterSpacing: -0.6,
                      ),
                    ),
                    if (subtitle != null) ...<Widget>[
                      const SizedBox(height: 7),
                      Text(
                        subtitle,
                        style: AppTypography.body.copyWith(fontSize: 13),
                      ),
                    ],
                    const SizedBox(height: 16),
                    Flexible(
                      child: SingleChildScrollView(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: children,
                        ),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Align(
                      alignment: Alignment.centerRight,
                      child: Hoverable(
                        onTap: () => Navigator.of(dialogContext).pop(),
                        builder: (bool hovered) => Container(
                          height: 38,
                          padding: const EdgeInsets.symmetric(horizontal: 16),
                          alignment: Alignment.center,
                          decoration: BoxDecoration(
                            color: hovered ? AppColors.veil(0x0F) : null,
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: AppColors.veil(0x1F)),
                          ),
                          child: Text(
                            AppStrings.cancel,
                            style: AppTypography.buttonSmall.copyWith(
                              color: AppColors.textSecondary,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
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
    this.onTap,
    this.subtitle,
    this.leading,
    this.tag,
    this.tagColor,
    this.destructive = false,
    super.key,
  });

  final String title;
  final String? subtitle;
  final Widget? leading;
  final String? tag;
  /// `null` vale el azul claro de la paleta activa: un valor por omisión en el
  /// constructor tendría que ser constante y no puede serlo (ADR-0045).
  final Color? tagColor;
  final bool destructive;

  /// `null` pinta la fila sin acción: un `InkWell` sin `onTap` no responde ni
  /// dibuja salpicadura.
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: AppColors.veil(0x09),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: BorderSide(color: AppColors.cardBorder),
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
                    style: AppTypography.buttonSmall.copyWith(
                      color: tagColor ?? AppColors.blueLight,
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
