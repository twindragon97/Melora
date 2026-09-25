/// Campo de texto del prototipo: etiqueta en mayúsculas y caja de 54 px
/// (M:L66-67, L107). Lo usan acceso, importación y el editor de playlists.
library;

import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';

/// Etiqueta de campo: mayúsculas, 11,5 px, tracking 1,4 (M:L66).
class FieldLabel extends StatelessWidget {
  const FieldLabel(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(text.toUpperCase(), style: AppTypography.fieldLabel);
  }
}

/// Caja de campo del prototipo: 54 px de alto, radio 16, fondo de superficie y
/// borde azul cuando está activa o rojo cuando hay error (M:L67, L107).
class FieldBox extends StatefulWidget {
  const FieldBox({
    required this.controller,
    this.hint,
    this.obscureText = false,
    this.hasError = false,
    this.keyboardType,
    this.autofocus = false,
    this.trailing,
    this.onChanged,
    this.onSubmitted,
    this.focusNode,
    super.key,
  });

  final TextEditingController controller;
  final String? hint;
  final bool obscureText;
  final bool hasError;
  final TextInputType? keyboardType;
  final bool autofocus;
  final Widget? trailing;
  final ValueChanged<String>? onChanged;
  final ValueChanged<String>? onSubmitted;

  /// Foco gestionado por quien usa el campo (por ejemplo, para devolverlo al
  /// campo de contraseña tras un login rechazado,
  /// `docs/specifications/m3-login.md` §6.2). Si es `null`, el campo se
  /// gestiona a sí mismo como hasta ahora.
  final FocusNode? focusNode;

  @override
  State<FieldBox> createState() => _FieldBoxState();
}

class _FieldBoxState extends State<FieldBox> {
  FocusNode? _ownedFocus;

  FocusNode get _focus => widget.focusNode ?? (_ownedFocus ??= FocusNode());

  @override
  void initState() {
    super.initState();
    _focus.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _ownedFocus?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final Color border = widget.hasError
        ? const Color(0x73FF4D5E)
        : _focus.hasFocus
        ? const Color(0x732E7BFF)
        : const Color(0x17FFFFFF);

    return Container(
      constraints: const BoxConstraints(minHeight: 54),
      padding: const EdgeInsets.symmetric(horizontal: 16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: border),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: TextField(
              controller: widget.controller,
              focusNode: _focus,
              obscureText: widget.obscureText,
              keyboardType: widget.keyboardType,
              autofocus: widget.autofocus,
              onChanged: widget.onChanged,
              onSubmitted: widget.onSubmitted,
              cursorColor: AppColors.blue,
              style: widget.obscureText
                  ? AppTypography.listTitle.copyWith(
                      fontSize: 16,
                      letterSpacing: 4,
                    )
                  : AppTypography.listTitle,
              decoration: InputDecoration(
                isCollapsed: true,
                border: InputBorder.none,
                hintText: widget.hint,
                hintStyle: AppTypography.listTitle.copyWith(
                  color: AppColors.textFaint,
                ),
              ),
            ),
          ),
          if (widget.trailing != null) widget.trailing!,
        ],
      ),
    );
  }
}
