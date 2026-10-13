import 'package:flutter/material.dart';

/// Reemplaza al tooltip visual por una etiqueta de accesibilidad.
///
/// Hasta 2026-10-13 este widget era `MeloraTooltip`, un envoltorio de
/// [Tooltip] con su propio nodo de semántica: apaño de
/// `flutter/flutter#182444`, donde el overlay de un [Tooltip]
/// (`OverlayPortal`) deja un nodo huérfano en el árbol de semántica de
/// Windows al cambiar de pantalla, y el puente de accesibilidad revienta con
/// `accessibility_bridge.cc Failed to update ui::AXTree`.
///
/// La bisección hecha con el owner el 2026-10-13 midió que envolver no
/// bastaba -- el fallo seguía reproduciéndose con `Semantics(container:
/// true)` alrededor del ancla -- y que una build **sin ningún `Tooltip`** en
/// la shell de escritorio aguantó cambiar de ventana varias veces, navegar
/// rápido por todos los menús, y navegar mientras sonaba una canción, sin
/// una sola línea de `accessibility_bridge` en el log. Así que se retiran
/// los `Tooltip` de la shell en vez de seguir intentando contenerlos.
///
/// El cartelito visual al pasar el ratón desaparece a propósito: ninguno de
/// los dos HTML de diseño (`Melora App.dc.html`,
/// `Melora App Desktop.dc.html`) pide tooltips -- los añadimos nosotros --
/// así que perderlo restaura fidelidad en vez de quitar algo pedido. Pero el
/// `Tooltip` también era lo único que daba nombre accesible a estos botones
/// de icono: por eso no basta con quitarlo sin más, y este widget pasa ese
/// mismo texto a [Semantics.label], para que un lector de pantalla siga
/// anunciando el control.
///
/// Si alguien reintroduce un tooltip visual aquí sin revisar esta historia,
/// reintroduce flutter/flutter#182444.
class AccessibleLabel extends StatelessWidget {
  const AccessibleLabel({super.key, required this.label, required this.child});

  final String label;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Semantics(label: label, button: true, child: child);
  }
}
