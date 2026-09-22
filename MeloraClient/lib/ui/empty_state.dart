import 'package:flutter/material.dart';

import '../app/theme/app_gradients.dart';
import '../app/theme/melora_shell.dart';
import 'state_layout.dart';

/// Lista o sección vacía (M:L439-446): círculo rosa-violeta, título,
/// explicación y una llamada a la acción opcional.
class EmptyState extends StatelessWidget {
  const EmptyState({
    required this.icon,
    required this.title,
    required this.shell,
    this.message,
    this.actionLabel,
    this.onActionTap,
    super.key,
  });

  final IconData icon;
  final String title;
  final MeloraShell shell;
  final String? message;
  final String? actionLabel;
  final VoidCallback? onActionTap;

  @override
  Widget build(BuildContext context) {
    return StateLayout(
      icon: icon,
      title: title,
      message: message,
      actionLabel: actionLabel,
      onActionTap: onActionTap,
      tileGradient: AppGradients.emptyList,
      shell: shell,
    );
  }
}
