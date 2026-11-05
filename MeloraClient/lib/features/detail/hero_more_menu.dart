/// Botón «…» de la cabecera de artista y de álbum (M23c D-324): abre un menú
/// con las acciones de la página, hoy solo «Go to radio». Usa el mismo
/// mecanismo que el menú de pista: hoja inferior en móvil y diálogo centrado en
/// escritorio (`showMeloraSheet`).
library;

import 'package:flutter/material.dart';

import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import 'detail_scaffold.dart' show HeroSquareButton;

/// Una fila del menú de la cabecera.
class HeroMenuAction {
  const HeroMenuAction({required this.label, required this.onSelected});

  final String label;
  final VoidCallback onSelected;
}

class HeroMoreButton extends StatelessWidget {
  const HeroMoreButton({
    required this.menuTitle,
    required this.actions,
    super.key,
  });

  /// Título del menú: el nombre del artista o del álbum.
  final String menuTitle;
  final List<HeroMenuAction> actions;

  @override
  Widget build(BuildContext context) {
    return HeroSquareButton(
      icon: Icons.more_horiz_rounded,
      tooltip: AppStrings.heroMoreOptions,
      onPressed: () => showMeloraSheet<void>(
        context: context,
        title: menuTitle,
        children: <Widget>[
          for (final HeroMenuAction action in actions)
            SheetRow(
              title: action.label,
              onTap: () {
                closeMeloraSheet(context);
                action.onSelected();
              },
            ),
        ],
      ),
    );
  }
}
