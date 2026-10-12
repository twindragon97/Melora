import 'package:flutter/material.dart';

/// Envoltura de [Tooltip] que añade su propio nodo de semántica.
///
/// Apaño de `flutter/flutter#182444` (abierta, P2, sin corrección fusionada
/// a 2026-10-12). El overlay de un [Tooltip] usa `OverlayPortal`, y su nodo
/// queda injertado por identificador de traversal al hijo del tooltip. Al
/// cambiar de pantalla, `sendSemanticsUpdate()` desengancha ese overlay sin
/// avisar a su padre, y el puente de accesibilidad de Windows revienta con
/// `accessibility_bridge.cc Failed to update ui::AXTree` porque sigue
/// referenciando un nodo que ya no existe. Medido en nuestro propio volcado:
/// cada tooltip de la shell llevaba `traversalParentIdentifier:
/// _OverlayPortalState#...`.
///
/// El apaño -- documentado por otro reportante como mitigación en
/// producción, no como solución -- es envolver el **ancla** de cada tooltip
/// (no una región entera: eso se probó y no basta) en
/// `Semantics(container: true)`, para que el nodo del tooltip no pueda
/// quedar huérfano del árbol cuando el overlay se desengancha.
///
/// No es un patrón de diseño: es un parche de una incidencia ajena del
/// motor. **Se retira en cuanto flutter/flutter#182444 traiga una corrección
/// fusionada**, sustituyendo los usos de vuelta por [Tooltip] directo.
class MeloraTooltip extends StatelessWidget {
  const MeloraTooltip({super.key, required this.message, required this.child});

  final String message;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Tooltip(
      message: message,
      child: Semantics(container: true, child: child),
    );
  }
}
