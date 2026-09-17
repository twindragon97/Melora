import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';

/// Botón secundario "ghost" de Melora: contorno, sin relleno.
///
/// Cubre los cuatro estados de la especificación: normal, presionado,
/// cargando y deshabilitado, con [disabledReason] como apoyo: `Tooltip` en
/// desktop, texto debajo del botón en móvil
/// (`m0-client-architecture.md` §1.4).
class GhostButton extends StatefulWidget {
  const GhostButton({
    required this.label,
    required this.onPressed,
    required this.shell,
    this.isLoading = false,
    this.disabledReason,
    super.key,
  });

  final String label;

  /// `null` deshabilita el botón.
  final VoidCallback? onPressed;
  final MeloraShell shell;
  final bool isLoading;

  /// Texto de apoyo cuando el botón está deshabilitado.
  final String? disabledReason;

  @override
  State<GhostButton> createState() => _GhostButtonState();
}

class _GhostButtonState extends State<GhostButton> {
  bool _isPressed = false;

  bool get _isDisabled => widget.onPressed == null;

  @override
  Widget build(BuildContext context) {
    final VoidCallback? effectiveOnTap = _isDisabled || widget.isLoading
        ? null
        : widget.onPressed;
    final Color foreground = _isDisabled
        ? AppColors.textDisabled
        : AppColors.textPrimary;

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
          height: AppSpacing.buttonHeight,
          padding: const EdgeInsets.symmetric(horizontal: AppSpacing.xl),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            border: Border.all(color: foreground),
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
          child: widget.isLoading
              ? SizedBox(
                  width: AppSpacing.buttonLoadingIndicatorSize,
                  height: AppSpacing.buttonLoadingIndicatorSize,
                  child: CircularProgressIndicator(
                    strokeWidth: AppSpacing.loadingIndicatorStrokeWidth,
                    color: foreground,
                  ),
                )
              : Text(
                  widget.label,
                  style: AppTypography.button.copyWith(color: foreground),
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
