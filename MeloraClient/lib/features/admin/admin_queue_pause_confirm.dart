/// Confirmación de «Pause the whole queue» (M24c-2; móvil 03 y escritorio D03 de
/// `docs/design/m24c-*.html`). Solo se pide al pausar: reanudar no pregunta
/// (D-343 P12, suposición revisable).
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_invite_create.dart' show AdminFlowButton;

/// Hoja inferior en móvil (03), diálogo en escritorio (D03). Devuelve `true`
/// solo si la persona pulsa «Pause downloads»; cerrar por fuera o «Cancel» es
/// `false`.
Future<bool> showPauseQueueConfirm(
  BuildContext context, {
  required bool isDesktop,
}) {
  final Future<bool?> confirmed = isDesktop
      ? showDialog<bool>(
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
                  child: const _PauseQueueConfirm(isDesktop: true),
                ),
              ),
            ),
          ),
        )
      : showModalBottomSheet<bool>(
          context: context,
          useRootNavigator: true,
          isScrollControlled: true,
          backgroundColor: Colors.transparent,
          barrierColor: AppColors.sheetScrim,
          builder: (BuildContext sheetContext) => DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: const BorderRadius.vertical(
                top: Radius.circular(26),
              ),
              border: Border(
                top: BorderSide(color: AppColors.interactiveFillHighlight),
              ),
            ),
            child: const SafeArea(
              top: false,
              child: Padding(
                padding: EdgeInsets.fromLTRB(20, 14, 20, 28),
                child: _PauseQueueConfirm(isDesktop: false),
              ),
            ),
          ),
        );
  return confirmed.then((bool? value) => value ?? false);
}

class _PauseQueueConfirm extends StatelessWidget {
  const _PauseQueueConfirm({required this.isDesktop});

  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    final double gap = isDesktop ? 16 : 12;
    final Widget cancel = AdminFlowButton(
      key: const ValueKey<String>('pause-queue-cancel'),
      label: AppStrings.cancel,
      isSecondary: true,
      isDesktop: isDesktop,
      onPressed: () => Navigator.of(context).pop(false),
    );
    final Widget confirm = AdminFlowButton(
      key: const ValueKey<String>('pause-queue-confirm'),
      label: AppStrings.adminPauseConfirmAction,
      isDesktop: isDesktop,
      onPressed: () => Navigator.of(context).pop(true),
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
          AppStrings.adminPauseConfirmTitle,
          style: AppTypography.sheetTitle.copyWith(
            fontSize: isDesktop ? 20 : 19,
            letterSpacing: isDesktop ? -0.6 : -0.5,
          ),
        ),
        SizedBox(height: gap),
        Text(
          AppStrings.adminPauseConfirmBody,
          style: TextStyle(
            fontSize: 13.5,
            height: 1.55,
            fontWeight: FontWeight.w500,
            color: AppColors.textMuted,
          ),
        ),
        SizedBox(height: gap),
        if (isDesktop)
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: <Widget>[cancel, const SizedBox(width: 10), confirm],
          )
        else ...<Widget>[confirm, const SizedBox(height: 12), cancel],
      ],
    );
  }
}
