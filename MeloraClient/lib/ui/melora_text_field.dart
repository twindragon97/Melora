import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';

/// Campo de texto único de Melora: fondo relleno, sin borde visible en
/// reposo y borde de acento al enfocar. Usado por las pantallas de acceso
/// (bloque B6a) y por cualquier formulario futuro que necesite un campo de
/// texto simple.
class MeloraTextField extends StatelessWidget {
  const MeloraTextField({
    required this.label,
    required this.controller,
    this.obscureText = false,
    this.errorText,
    this.suffix,
    this.keyboardType,
    this.autofocus = false,
    this.onChanged,
    this.onSubmitted,
    this.textInputAction,
    this.enabled = true,
    this.semanticLabel,
    super.key,
  });

  /// Nombre para el lector de pantalla cuando [label] va vacío por diseño.
  final String? semanticLabel;

  /// `false` atenúa el campo y no deja editarlo (p. ej. mientras guarda).
  final bool enabled;

  final String label;
  final TextEditingController controller;
  final bool obscureText;

  /// `null` no muestra ningún error debajo del campo.
  final String? errorText;

  /// Control adicional al final del campo (por ejemplo, el botón
  /// "Show"/"Hide" de un campo de contraseña).
  final Widget? suffix;
  final TextInputType? keyboardType;
  final bool autofocus;

  /// Se notifica en cada pulsación. Lo usan las pantallas que reaccionan al
  /// texto mientras se escribe, como la búsqueda.
  final ValueChanged<String>? onChanged;

  /// Se notifica al confirmar el campo (Enter en escritorio, la acción del
  /// teclado en móvil). `null` mantiene el comportamiento por defecto.
  final ValueChanged<String>? onSubmitted;
  final TextInputAction? textInputAction;

  static final OutlineInputBorder _border = OutlineInputBorder(
    borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
    borderSide: BorderSide.none,
  );

  static final OutlineInputBorder _focusedBorder = OutlineInputBorder(
    borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
    borderSide: const BorderSide(color: AppColors.blue),
  );

  static final OutlineInputBorder _errorBorder = OutlineInputBorder(
    borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
    borderSide: const BorderSide(color: AppColors.error),
  );

  @override
  Widget build(BuildContext context) {
    return Opacity(
      opacity: enabled ? 1 : 0.6,
      child: semanticLabel == null
          ? _field()
          : Semantics(label: semanticLabel, child: _field()),
    );
  }

  Widget _field() {
    return TextField(
      enabled: enabled,
      controller: controller,
      obscureText: obscureText,
      keyboardType: keyboardType,
      autofocus: autofocus,
      onChanged: onChanged,
      onSubmitted: onSubmitted,
      textInputAction: textInputAction,
      style: AppTypography.body,
      cursorColor: AppColors.blue,
      decoration: InputDecoration(
        labelText: label.isEmpty ? null : label,
        labelStyle: AppTypography.caption,
        errorText: errorText,
        errorStyle: AppTypography.caption.copyWith(color: AppColors.error),
        errorMaxLines: 2,
        suffixIcon: suffix,
        filled: true,
        fillColor: AppColors.surfaceRaised,
        contentPadding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.lg,
          vertical: AppSpacing.md,
        ),
        border: _border,
        enabledBorder: _border,
        focusedBorder: _focusedBorder,
        errorBorder: _errorBorder,
        focusedErrorBorder: _errorBorder,
      ),
    );
  }
}
