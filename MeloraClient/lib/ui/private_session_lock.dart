/// Candado sobre el avatar mientras la sesión privada está activa (D-171).
///
/// Es el único indicio visible fuera de Privacy de que lo que suena no se
/// registra. Se apaga solo al desactivar o caducar la sesión, porque el
/// controlador (C2) notifica en ambos casos.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../state/private_session_controller.dart';
import 'strings/app_strings.dart';

/// Clave del candado, para localizarlo en pruebas.
const Key privateSessionLockKey = Key('private-session-lock');

class PrivateSessionLock extends ConsumerWidget {
  const PrivateSessionLock({required this.child, this.size = 14, super.key});

  /// El avatar que se decora.
  final Widget child;

  /// Diámetro del círculo del candado.
  final double size;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Se observa el estado para repintar; `isActive` compara con el reloj.
    ref.watch(privateSessionControllerProvider);
    final bool isActive = ref
        .read(privateSessionControllerProvider.notifier)
        .isActive;
    if (!isActive) {
      return child;
    }

    return Stack(
      clipBehavior: Clip.none,
      children: <Widget>[
        child,
        Positioned(
          right: -size * 0.2,
          bottom: -size * 0.2,
          child: Semantics(
            label: AppStrings.privacyPrivateSession,
            child: Container(
              key: privateSessionLockKey,
              width: size,
              height: size,
              decoration: BoxDecoration(
                color: AppColors.surfaceRaised,
                shape: BoxShape.circle,
                border: Border.all(color: AppColors.desktopChrome, width: 1.5),
              ),
              child: Icon(
                Icons.lock_rounded,
                size: size * 0.62,
                color: AppColors.textPrimary,
              ),
            ),
          ),
        ),
      ],
    );
  }
}
