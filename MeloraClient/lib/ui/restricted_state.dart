import 'package:flutter/material.dart';

import '../app/theme/melora_shell.dart';
import 'state_layout.dart';
import 'strings/app_strings.dart';

/// Sección a la que al usuario le faltan permisos. El texto dice que faltan
/// permisos **sin revelar qué contiene** la sección. Ocultar en el cliente no
/// es seguridad: el servidor valida cada petición (`D-05`).
class RestrictedState extends StatelessWidget {
  const RestrictedState({
    required this.shell,
    this.icon = Icons.lock_outline,
    this.title = AppStrings.restrictedStateTitle,
    this.message = AppStrings.restrictedStateMessage,
    this.actionLabel,
    this.onActionTap,
    super.key,
  });

  final MeloraShell shell;
  final IconData icon;
  final String title;
  final String message;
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
      tileGradient: StateGradients.restricted,
      shell: shell,
    );
  }
}
