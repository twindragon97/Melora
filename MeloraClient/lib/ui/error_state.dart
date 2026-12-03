import 'package:flutter/material.dart';

import '../app/theme/melora_shell.dart';
import 'state_layout.dart';
import 'strings/app_strings.dart';

/// Sección que no se ha podido cargar, con la opción de reintentar. Misma
/// anatomía que el estado vacío, con el círculo teñido de rojo.
class ErrorState extends StatelessWidget {
  const ErrorState({
    required this.icon,
    required this.title,
    required this.shell,
    this.message,
    this.onRetry,
    this.retryLabel,
    super.key,
  });

  final IconData icon;
  final String title;
  final MeloraShell shell;
  final String? message;
  final VoidCallback? onRetry;
  final String? retryLabel;

  @override
  Widget build(BuildContext context) {
    return StateLayout(
      icon: icon,
      title: title,
      message: message,
      actionLabel: onRetry == null ? null : retryLabel ?? AppStrings.retry,
      onActionTap: onRetry,
      tileGradient: StateGradients.error,
      shell: shell,
    );
  }
}
