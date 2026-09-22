// `LayoutResolver` es el único sitio de la app que decide el shell y la
// densidad (`D-22`). Estas pruebas fijan los tres cortes de ancho y la regla
// dura de que ningún otro fichero de `lib/` consulta `Platform.`.

import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_spacing.dart';
import 'package:melora_client/app/theme/melora_shell.dart';

void main() {
  group('densidad de escritorio (D-22)', () {
    test('por debajo de 1100 el sidebar va compacto', () {
      expect(LayoutResolver.densityFor(960), DesktopDensity.compact);
      expect(
        LayoutResolver.densityFor(AppSpacing.desktopCompactBreakpoint - 1),
        DesktopDensity.compact,
      );
    });

    test('entre 1100 y 1279 el panel derecho va en overlay', () {
      expect(
        LayoutResolver.densityFor(AppSpacing.desktopCompactBreakpoint),
        DesktopDensity.overlay,
      );
      expect(
        LayoutResolver.densityFor(AppSpacing.desktopFullBreakpoint - 1),
        DesktopDensity.overlay,
      );
    });

    test('desde 1280 el layout es completo', () {
      expect(
        LayoutResolver.densityFor(AppSpacing.desktopFullBreakpoint),
        DesktopDensity.full,
      );
      expect(LayoutResolver.densityFor(1920), DesktopDensity.full);
    });
  });

  group('shell activo', () {
    test('el override manda sobre la plataforma real', () {
      for (final MeloraShell shell in MeloraShell.values) {
        final ProviderContainer container = ProviderContainer(
          overrides: [platformOverrideProvider.overrideWithValue(shell)],
        );
        addTearDown(container.dispose);
        expect(container.read(meloraShellProvider), shell);
      }
    });

    test('sin override, esta máquina de desarrollo resuelve escritorio', () {
      final ProviderContainer container = ProviderContainer();
      addTearDown(container.dispose);
      expect(
        container.read(meloraShellProvider),
        Platform.isAndroid ? MeloraShell.mobile : MeloraShell.desktop,
      );
    });
  });

  testWidgets('densityOf lee el ancho de la ventana', (
    WidgetTester tester,
  ) async {
    late DesktopDensity density;
    await tester.pumpWidget(
      MediaQuery(
        data: const MediaQueryData(size: Size(1000, 800)),
        child: Builder(
          builder: (BuildContext context) {
            density = LayoutResolver.densityOf(context);
            return const SizedBox.shrink();
          },
        ),
      ),
    );
    expect(density, DesktopDensity.compact);
  });

  test('regla dura: solo LayoutResolver consulta Platform.', () {
    final List<String> offenders = <String>[];
    for (final FileSystemEntity entity in Directory(
      'lib',
    ).listSync(recursive: true)) {
      if (entity is! File || !entity.path.endsWith('.dart')) {
        continue;
      }
      if (entity.path.endsWith('layout_resolver.dart')) {
        continue;
      }
      if (entity.readAsStringSync().contains('Platform.')) {
        offenders.add(entity.path);
      }
    }
    expect(offenders, isEmpty);
  });
}
