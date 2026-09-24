/// Único punto de toda la aplicación donde se decide el shell visual
/// (`D-22`) y, dentro de escritorio, la densidad de layout según el ancho
/// de ventana.
///
/// REGLA DURA: ningún otro fichero de `lib/` puede consultar `Platform.` ni
/// decidir su estructura mirando `MediaQuery` directamente. Todo pasa por
/// [LayoutResolver]: el shell se obtiene con `ref.watch(meloraShellProvider)`
/// y la densidad de escritorio con `LayoutResolver.densityOf(context)`. Esa
/// restricción se comprueba en `test/navigation/layout_resolver_test.dart`.
library;

import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'theme/app_spacing.dart';
import 'theme/melora_shell.dart';

/// Sustituye la plataforma detectada. `null` en producción: se usa
/// `Platform.isAndroid` / `Platform.isWindows` real. Los tests la
/// sobrescriben con `platformOverrideProvider.overrideWithValue(...)` para
/// poder probar los dos shells desde una misma máquina de desarrollo.
final Provider<MeloraShell?> platformOverrideProvider = Provider<MeloraShell?>(
  (Ref ref) => null,
);

/// Shell activo, derivado de [platformOverrideProvider] o de la plataforma
/// real. Los widgets leen esto, nunca `Platform` directamente.
final Provider<MeloraShell> meloraShellProvider = Provider<MeloraShell>(
  (Ref ref) => LayoutResolver.shellOf(ref),
);

/// Densidad del layout de escritorio, según el ancho disponible (`D-22`).
/// No aplica a móvil.
enum DesktopDensity {
  /// <1100 px: sidebar compacto a iconos (y panel derecho en overlay).
  compact,

  /// 1100-1279 px: sidebar completo, panel derecho como overlay.
  overlay,

  /// >=1280 px: layout completo, sin overlays.
  full,
}

abstract final class LayoutResolver {
  LayoutResolver._();

  /// Resuelve el shell activo. Android -> móvil, Windows (y cualquier otra
  /// plataforma de escritorio no contemplada) -> escritorio.
  static MeloraShell shellOf(Ref ref) {
    final MeloraShell? override = ref.watch(platformOverrideProvider);
    if (override != null) {
      return override;
    }
    return Platform.isAndroid ? MeloraShell.mobile : MeloraShell.desktop;
  }

  /// Densidad de escritorio para un ancho concreto. Función pura, sin
  /// `BuildContext`, para que los tres cortes se puedan probar sin montar
  /// un árbol de widgets.
  static DesktopDensity densityFor(double width) {
    if (width < AppSpacing.desktopCompactBreakpoint) {
      return DesktopDensity.compact;
    }
    if (width < AppSpacing.desktopFullBreakpoint) {
      return DesktopDensity.overlay;
    }
    return DesktopDensity.full;
  }

  /// Densidad de escritorio para el ancho actual de [context]. Único punto
  /// de la app que consulta `MediaQuery` con ese propósito.
  static DesktopDensity densityOf(BuildContext context) {
    return densityFor(MediaQuery.sizeOf(context).width);
  }

  /// Nombre de plataforma para `X-Melora-Client`
  /// (`docs/decisions/0011-api-contract-and-versioning.md` §1). `lib/data/
  /// api/` consume este valor ya resuelto: sigue siendo cierto que ningún
  /// otro fichero de `lib/` consulta `Platform.` directamente.
  static String platformName() {
    if (Platform.isAndroid) {
      return 'android';
    }
    if (Platform.isWindows) {
      return 'windows';
    }
    if (Platform.isLinux) {
      return 'linux';
    }
    if (Platform.isMacOS) {
      return 'macos';
    }
    if (Platform.isIOS) {
      return 'ios';
    }
    return 'unknown';
  }
}
