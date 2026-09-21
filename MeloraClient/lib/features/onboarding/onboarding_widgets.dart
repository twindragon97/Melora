/// Piezas comunes de las pantallas de acceso, copiadas del prototipo
/// (M:L58-127): fondo con halo, etiqueta de campo en mayúsculas, caja de campo
/// de 54 px y banner de estado con punto de color.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';

/// Ruta del logo de Melora, copiado de `Melora UI-UX Design/assets/`.
const String meloraLogoAsset = 'assets/images/melora-logo.png';

/// Fondo de una pantalla de acceso: color de la app con un halo radial arriba
/// del color que se pase (`radial-gradient(460px 320px at 50% 0%, …)`).
class OnboardingBackground extends StatelessWidget {
  const OnboardingBackground({
    required this.glow,
    required this.child,
    super.key,
  });

  final Color glow;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: BoxDecoration(
        color: AppColors.app,
        gradient: RadialGradient(
          center: Alignment.topCenter,
          radius: 1.1,
          colors: <Color>[glow, glow.withValues(alpha: 0)],
          stops: const <double>[0, 0.7],
        ),
      ),
      child: child,
    );
  }
}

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

  @override
  State<FieldBox> createState() => _FieldBoxState();
}

class _FieldBoxState extends State<FieldBox> {
  final FocusNode _focus = FocusNode();

  @override
  void initState() {
    super.initState();
    _focus.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _focus.dispose();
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

/// Banner de estado de la conexión (M:L71-77): punto de color, título y
/// explicación, sobre un fondo teñido del mismo color.
class StatusBanner extends StatelessWidget {
  const StatusBanner({
    required this.color,
    required this.title,
    this.message,
    super.key,
  });

  final Color color;
  final String title;
  final String? message;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Container(
            width: 7,
            height: 7,
            margin: const EdgeInsets.only(top: 6),
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: 9),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: AppTypography.listTitle.copyWith(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: color,
                  ),
                ),
                if (message != null) ...<Widget>[
                  const SizedBox(height: 3),
                  Text(
                    message!,
                    style: AppTypography.caption.copyWith(height: 1.45),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}
