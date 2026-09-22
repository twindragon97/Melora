/// Medidas de página comunes del prototipo móvil.
///
/// El prototipo pinta una status bar falsa de 34 px y empieza el contenido a
/// 46 px del borde; en un teléfono real la status bar es la del sistema, así
/// que tras el `SafeArea` quedan 12 px. Al pie deja 150 px para que el
/// mini-player y la barra de navegación no tapen el último elemento.
library;

import 'package:flutter/widgets.dart';

/// Separación entre la status bar y el contenido de una pestaña.
const double pageTopGap = 12;

/// Margen lateral de todas las pantallas (M:L131, `padding:0 20px`).
const double pageSideGap = 20;

/// Hueco inferior bajo el último elemento de una pestaña.
const double pageBottomGap = 150;

/// Carril horizontal de tarjetas (M:L141, `overflow-x:auto;padding:0 20px 4px`).
///
/// Usa una fila dentro de un scroll horizontal en lugar de un `ListView`: así
/// toma la altura de su contenido y no hay que reservarla a mano, que es lo que
/// provocaba los desbordamientos de la versión anterior.
class Rail extends StatelessWidget {
  const Rail({required this.children, this.gap = 12, super.key});

  final List<Widget> children;
  final double gap;

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.fromLTRB(pageSideGap, 0, pageSideGap, 4),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          for (int i = 0; i < children.length; i++) ...<Widget>[
            if (i > 0) SizedBox(width: gap),
            children[i],
          ],
        ],
      ),
    );
  }
}
