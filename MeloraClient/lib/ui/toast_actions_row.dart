import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../state/toast_controller.dart';

/// Botones de un toast con acciones, compartidos por los dos shells. Pulsar
/// uno cierra el toast y luego ejecuta la acción.
class ToastActionsRow extends ConsumerWidget {
  const ToastActionsRow({required this.actions, super.key});

  final List<ToastAction> actions;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Wrap(
      spacing: 4,
      children: <Widget>[
        for (final ToastAction action in actions)
          TextButton(
            onPressed: () {
              ref.read(toastControllerProvider.notifier).dismiss();
              action.onPressed();
            },
            child: Text(
              action.label,
              style: AppTypography.body.copyWith(
                fontSize: 13,
                fontWeight: FontWeight.w700,
                color: AppColors.textPrimary,
              ),
            ),
          ),
      ],
    );
  }
}
