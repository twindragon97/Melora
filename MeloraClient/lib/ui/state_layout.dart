import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'button_size.dart';
import 'primary_button.dart';

/// Anatomía común de los estados vacío, de error y restringido, copiada del
/// prototipo (M:L296-303 y L440-445): un círculo de 100 px con degradado y un
/// icono tenue, título de 19 px, explicación de 13,5 px y una llamada a la
/// acción en píldora con el degradado cian.
///
/// Las tres variantes solo cambian el color del círculo; por eso comparten
/// este widget en lugar de repetir la maqueta.
class StateLayout extends StatelessWidget {
  const StateLayout({
    required this.icon,
    required this.title,
    required this.tileGradient,
    required this.shell,
    this.message,
    this.actionLabel,
    this.onActionTap,
    super.key,
  });

  final IconData icon;
  final String title;
  final Gradient tileGradient;
  final MeloraShell shell;
  final String? message;
  final String? actionLabel;
  final VoidCallback? onActionTap;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Container(
              width: 100,
              height: 100,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                gradient: tileGradient,
              ),
              // Desviación consciente del prototipo (decidida por el owner): el
              // prototipo lo pinta blanco fijo, pero los degradados son
              // translúcidos y en claro el icono desaparecía. Mismo alfa sobre
              // la tinta del tema: 0x8CFFFFFF en oscuro, tinta oscura en claro.
              child: Icon(icon, size: 38, color: AppColors.veil(0x8C)),
            ),
            const SizedBox(height: 13),
            Text(
              title,
              textAlign: TextAlign.center,
              style: AppTypography.sheetTitle,
            ),
            if (message != null) ...<Widget>[
              const SizedBox(height: 13),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 250),
                child: Text(
                  message!,
                  textAlign: TextAlign.center,
                  style: AppTypography.body,
                ),
              ),
            ],
            if (actionLabel != null) ...<Widget>[
              const SizedBox(height: 19),
              PrimaryButton(
                label: actionLabel!,
                size: ButtonSize.pill,
                cyan: true,
                shell: shell,
                onPressed: onActionTap,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Degradados de los tres estados.
abstract final class StateGradients {
  StateGradients._();

  static const LinearGradient error = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: <Color>[Color(0x3DFF4D5E), Color(0x298B3DFF)],
  );

  static const LinearGradient restricted = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: <Color>[Color(0x3DFFB238), Color(0x298B3DFF)],
  );
}
