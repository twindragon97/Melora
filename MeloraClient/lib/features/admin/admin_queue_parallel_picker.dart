/// Selector de «Maximum parallel jobs» (M24c-3; móvil 06 y escritorio D06 de
/// `docs/design/m24c-*.html`). Elegir un chip solo cambia la selección local:
/// nada se pide hasta «Save».
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_invite_create.dart' show AdminFlowButton;

/// Hoja inferior en móvil (06), diálogo en escritorio (D06). Devuelve el valor
/// elegido solo si la persona pulsa «Save»; «Cancel» o cerrar por fuera es
/// `null`. Con [current] igual al elegido también devuelve ese valor: decidir
/// si hay algo que pedir es de quien llama.
Future<int?> showParallelJobsPicker(
  BuildContext context, {
  required bool isDesktop,
  required int current,
  required int limit,
}) {
  if (isDesktop) {
    return showDialog<int>(
      context: context,
      useRootNavigator: true,
      barrierColor: AppColors.sheetScrim,
      builder: (BuildContext dialogContext) => Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: Material(
            type: MaterialType.transparency,
            child: Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: AppColors.surface,
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: AppColors.modalBorder),
                // `0 40px 80px -30px` del `.modal`.
                boxShadow: <BoxShadow>[
                  BoxShadow(
                    color: AppColors.modalShadow,
                    offset: const Offset(0, 40),
                    blurRadius: 80,
                    spreadRadius: -30,
                  ),
                ],
              ),
              child: _ParallelJobsPicker(
                isDesktop: true,
                current: current,
                limit: limit,
              ),
            ),
          ),
        ),
      ),
    );
  }
  return showModalBottomSheet<int>(
    context: context,
    useRootNavigator: true,
    isScrollControlled: true,
    backgroundColor: Colors.transparent,
    barrierColor: AppColors.sheetScrim,
    builder: (BuildContext sheetContext) => DecoratedBox(
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(26)),
        border: Border(
          top: BorderSide(color: AppColors.interactiveFillHighlight),
        ),
      ),
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 14, 20, 28),
          child: _ParallelJobsPicker(
            isDesktop: false,
            current: current,
            limit: limit,
          ),
        ),
      ),
    ),
  );
}

class _ParallelJobsPicker extends StatefulWidget {
  const _ParallelJobsPicker({
    required this.isDesktop,
    required this.current,
    required this.limit,
  });

  final bool isDesktop;
  final int current;
  final int limit;

  @override
  State<_ParallelJobsPicker> createState() => _ParallelJobsPickerState();
}

class _ParallelJobsPickerState extends State<_ParallelJobsPicker> {
  late int _selected = widget.current;

  @override
  Widget build(BuildContext context) {
    final bool isDesktop = widget.isDesktop;
    final double gap = isDesktop ? 16 : 12;
    final Widget cancel = AdminFlowButton(
      key: const ValueKey<String>('parallel-cancel'),
      label: AppStrings.cancel,
      isSecondary: true,
      isDesktop: isDesktop,
      onPressed: () => Navigator.of(context).pop(),
    );
    final Widget save = AdminFlowButton(
      key: const ValueKey<String>('parallel-save'),
      label: AppStrings.adminParallelSave,
      isDesktop: isDesktop,
      onPressed: () => Navigator.of(context).pop(_selected),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (!isDesktop) ...<Widget>[
          Center(
            child: Container(
              width: 42,
              height: 4,
              decoration: BoxDecoration(
                color: AppColors.tint(Colors.white, 0.18),
                borderRadius: BorderRadius.circular(3),
              ),
            ),
          ),
          // 6 px de margen de `.grab` más 12 px de `gap` de `.sheet`.
          const SizedBox(height: 18),
        ],
        Text(
          AppStrings.adminMaxParallelJobs,
          style: AppTypography.sheetTitle.copyWith(
            fontSize: isDesktop ? 20 : 19,
            letterSpacing: isDesktop ? -0.6 : -0.5,
          ),
        ),
        SizedBox(height: gap),
        Text(
          AppStrings.adminParallelBody,
          style: TextStyle(
            fontSize: 13.5,
            // `.lead` (escritorio) 1.55; `.hint` (móvil) 1.45.
            height: isDesktop ? 1.55 : 1.45,
            fontWeight: FontWeight.w500,
            color: AppColors.textMuted,
          ),
        ),
        SizedBox(height: gap),
        // `.chips.wide`: en móvil reparten el ancho; en escritorio miden 64.
        Row(
          mainAxisSize: isDesktop ? MainAxisSize.min : MainAxisSize.max,
          children: <Widget>[
            for (int value = 1; value <= widget.limit; value++) ...<Widget>[
              if (value > 1) const SizedBox(width: 8),
              if (isDesktop)
                SizedBox(width: 64, child: _chip(value))
              else
                Expanded(child: _chip(value)),
            ],
          ],
        ),
        SizedBox(height: gap),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
          decoration: BoxDecoration(
            color: AppColors.tint(AppColors.warning, 0.10),
            borderRadius: BorderRadius.circular(isDesktop ? 12 : 14),
            border: Border.all(color: AppColors.tint(AppColors.warning, 0.25)),
          ),
          child: Text(
            AppStrings.adminParallelWarning,
            style: AppTypography.caption.copyWith(
              fontSize: 12.5,
              height: 1.5,
              color: AppColors.warningLight,
            ),
          ),
        ),
        SizedBox(height: gap),
        if (isDesktop)
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: <Widget>[cancel, const SizedBox(width: 10), save],
          )
        else ...<Widget>[save, const SizedBox(height: 12), cancel],
      ],
    );
  }

  Widget _chip(int value) {
    final bool isOn = value == _selected;
    return Semantics(
      button: true,
      selected: isOn,
      label: '$value',
      excludeSemantics: true,
      child: GestureDetector(
        key: ValueKey<String>('parallel-chip-$value'),
        onTap: () => setState(() => _selected = value),
        child: Container(
          padding: EdgeInsets.symmetric(vertical: widget.isDesktop ? 9 : 11),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: isOn
                ? AppColors.tint(AppColors.blue, 0.2)
                : AppColors.tint(Colors.white, 0.07),
            borderRadius: BorderRadius.circular(99),
            // Borde de 1 px en todos: la maqueta usa `inset box-shadow`, que no
            // cambia el tamaño, y `Border.all` solo en el marcado sumaría 2 px.
            border: Border.all(
              color: isOn
                  ? AppColors.tint(AppColors.blue, 0.5)
                  : Colors.transparent,
            ),
          ),
          child: Text(
            '$value',
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: isOn ? AppColors.blueLight : AppColors.textSecondary,
            ),
          ),
        ),
      ),
    );
  }
}
