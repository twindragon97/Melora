/// Ámbito raíz de la paleta (ADR-0045): resuelve el modo de tema —oscuro,
/// claro o el del sistema— y fija la paleta activa de [AppColors].
///
/// Generaliza `ReducedMotionScope`, con una diferencia que importa: aquel
/// propaga por `MediaQuery`, que es un `InheritedWidget` y avisa a quien lo
/// lee. [AppColors] es un estado global y no avisa a nadie, y un subárbol
/// construido con `const` se salta la reconstrucción cuando su padre se
/// reconstruye. Por eso, al cambiar la paleta, este ámbito marca como sucios
/// a todos sus descendientes: es lo que hace `reassemble` en un hot reload.
///
/// Es el **único** que escribe la paleta activa (ADR-0045, riesgo 1.3).
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_palette.dart';
import '../state/preferences_controller.dart';

/// Paleta que corresponde a [mode] cuando el sistema está en [systemBrightness].
AppPalette resolvePalette(
  AppThemeMode mode,
  Brightness systemBrightness, {
  AppPalette dark = AppPalette.dark,
  AppPalette light = AppPalette.light,
}) {
  final bool isDark = switch (mode) {
    AppThemeMode.dark => true,
    AppThemeMode.light => false,
    AppThemeMode.system => systemBrightness == Brightness.dark,
  };
  return isDark ? dark : light;
}

class ThemeScope extends ConsumerStatefulWidget {
  const ThemeScope({
    required this.child,
    this.darkPalette = AppPalette.dark,
    this.lightPalette = AppPalette.light,
    super.key,
  });

  final Widget child;

  /// Inyectables para que una prueba pueda ver un cambio de verdad mientras la
  /// clara sea una copia de la oscura.
  final AppPalette darkPalette;
  final AppPalette lightPalette;

  @override
  ConsumerState<ThemeScope> createState() => _ThemeScopeState();
}

class _ThemeScopeState extends ConsumerState<ThemeScope> {
  @override
  Widget build(BuildContext context) {
    // Mantiene vivo el controlador que lee y escribe el modo guardado.
    ref.watch(preferencesControllerProvider.select((_) => 0));
    final AppThemeMode mode = ref.watch(themeModeProvider);
    final AppPalette palette = resolvePalette(
      mode,
      MediaQuery.platformBrightnessOf(context),
      dark: widget.darkPalette,
      light: widget.lightPalette,
    );
    if (!identical(palette, AppColors.active)) {
      AppColors.activate(palette);
      _markDescendantsDirty(context as Element);
    }
    return widget.child;
  }

  void _markDescendantsDirty(Element element) {
    element.visitChildren((Element child) {
      child.markNeedsBuild();
      _markDescendantsDirty(child);
    });
  }
}
