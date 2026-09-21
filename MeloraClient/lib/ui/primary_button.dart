import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'button_size.dart';

/// Botón primario de Melora: degradado que depende del [shell] activo
/// (`AppGradients.primary`).
///
/// Cubre los cuatro estados de la especificación: normal, presionado,
/// cargando y deshabilitado. Un control de una feature que aún no existe se
/// muestra igualmente, visible y deshabilitado, con [disabledReason] como
/// apoyo: `Tooltip` en desktop, texto debajo del botón en móvil
/// (`m0-client-architecture.md` §1.4).
class PrimaryButton extends StatefulWidget {
  const PrimaryButton({
    required this.label,
    required this.onPressed,
    required this.shell,
    this.isLoading = false,
    this.disabledReason,
    this.size = ButtonSize.medium,
    this.cyan = false,
    super.key,
  });

  final String label;

  /// `null` deshabilita el botón.
  final VoidCallback? onPressed;
  final MeloraShell shell;
  final bool isLoading;

  /// Texto de apoyo cuando el botón está deshabilitado.
  final String? disabledReason;

  final ButtonSize size;

  /// Usa el degradado que empieza en cian en lugar del azul. El prototipo lo
  /// reserva para Play, "Find music", "Discover music" y "Connect Last.fm".
  final bool cyan;

  @override
  State<PrimaryButton> createState() => _PrimaryButtonState();
}

class _PrimaryButtonState extends State<PrimaryButton> {
  bool _isPressed = false;

  bool get _isDisabled => widget.onPressed == null;

  @override
  Widget build(BuildContext context) {
    final VoidCallback? effectiveOnTap = _isDisabled || widget.isLoading
        ? null
        : widget.onPressed;

    final Widget button = GestureDetector(
      onTap: effectiveOnTap,
      onTapDown: effectiveOnTap == null
          ? null
          : (TapDownDetails details) => setState(() => _isPressed = true),
      onTapUp: effectiveOnTap == null
          ? null
          : (TapUpDetails details) => setState(() => _isPressed = false),
      onTapCancel: effectiveOnTap == null
          ? null
          : () => setState(() => _isPressed = false),
      child: Opacity(
        opacity: _isPressed ? AppColors.pressedOpacity : 1,
        child: Container(
          height: widget.size.height,
          padding: EdgeInsets.symmetric(
            horizontal: widget.size.horizontalPadding,
          ),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            gradient: _isDisabled
                ? null
                : widget.cyan
                ? AppGradients.ctaCyan
                : AppGradients.primary(widget.shell),
            color: _isDisabled ? AppColors.surfaceSunken : null,
            borderRadius: BorderRadius.circular(widget.size.radius),
            // Sombra violeta de los botones primarios grandes (M:L80).
            boxShadow: _isDisabled || widget.size == ButtonSize.pill
                ? null
                : const <BoxShadow>[
                    BoxShadow(
                      color: Color(0xE68B3DFF),
                      blurRadius: 34,
                      offset: Offset(0, 14),
                      spreadRadius: -14,
                    ),
                  ],
          ),
          child: widget.isLoading
              ? const SizedBox(
                  width: AppSpacing.buttonLoadingIndicatorSize,
                  height: AppSpacing.buttonLoadingIndicatorSize,
                  child: CircularProgressIndicator(
                    strokeWidth: AppSpacing.loadingIndicatorStrokeWidth,
                    color: AppColors.textPrimary,
                  ),
                )
              : Text(
                  widget.label,
                  style: widget.size.textStyle.copyWith(
                    color: _isDisabled
                        ? AppColors.textDisabled
                        : AppColors.textPrimary,
                  ),
                ),
        ),
      ),
    );

    final String? disabledReason = widget.disabledReason;
    if (!_isDisabled || disabledReason == null) {
      return button;
    }

    if (widget.shell == MeloraShell.desktop) {
      return Tooltip(message: disabledReason, child: button);
    }

    return Column(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        button,
        const SizedBox(height: AppSpacing.xs),
        Text(disabledReason, style: AppTypography.caption),
      ],
    );
  }
}
