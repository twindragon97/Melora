import 'package:flutter/widgets.dart';

/// Marca como sucios a todos los descendientes de [element], que es lo que hace
/// `reassemble` en un hot reload. Los ámbitos raíz de tema e idioma (ADR-0045)
/// lo necesitan porque su estado es global y no avisa a nadie, y un subárbol
/// `const` se salta la reconstrucción cuando su padre se reconstruye.
void markDescendantsDirty(Element element) {
  element.visitChildren((Element child) {
    child.markNeedsBuild();
    markDescendantsDirty(child);
  });
}
