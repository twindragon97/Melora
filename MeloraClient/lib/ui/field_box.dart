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
    this.autocorrect = true,
    this.enableSuggestions = true,
    super.key,
  });

  /// Los mismos valores por defecto que `TextField`. Se apagan en campos cuyo
  /// contenido no debe aprender el teclado (p. ej. el código de invitación).
  final bool autocorrect;
  final bool enableSuggestions;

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
    _focus.addListener(_handleFocusChange);
  }

  /// B4 (revisión M3): cuando `focusNode` viene del padre (por ejemplo,
  /// `LoginScreen._passwordFocusNode`) y cambia entre un `didUpdateWidget` y
  /// otro, el listener colgado en `initState` seguía en el nodo antiguo.
  /// Ese nodo sobrevive a este `State` -- no es suyo para destruirlo -- así
  /// que una notificación posterior llamaba a `setState` sobre un `State` ya
  /// desmontado.
  @override
  void didUpdateWidget(covariant FieldBox oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.focusNode == oldWidget.focusNode) {
      return;
    }
    final FocusNode previousFocus = oldWidget.focusNode ?? _ownedFocus!;
    previousFocus.removeListener(_handleFocusChange);
    if (oldWidget.focusNode != null && widget.focusNode == null) {
      // Antes lo daba el padre; ahora este campo tiene que gestionar el suyo.
      _ownedFocus = FocusNode();
    } else if (oldWidget.focusNode == null && widget.focusNode != null) {
      // Antes era propio; ahora lo da el padre, así que el propio sobra.
      _ownedFocus?.dispose();
      _ownedFocus = null;
    }
    _focus.addListener(_handleFocusChange);
  }

  void _handleFocusChange() => setState(() {});

  @override
  void dispose() {
    _focus.removeListener(_handleFocusChange);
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
              autocorrect: widget.autocorrect,
              enableSuggestions: widget.enableSuggestions,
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
