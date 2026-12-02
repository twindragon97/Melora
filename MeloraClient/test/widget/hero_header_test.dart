// Pruebas de `HeroHeader` (bloque B4b): variante móvil y desktop, los
// botones que recibe se pintan tal cual se los pasan, y el resumen
// agregado de descargas solo muestra los contadores distintos de cero.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_spacing.dart';
import 'package:melora_client/app/theme/app_typography.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/ui/hero_header.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Widget _wrap(Widget child, MeloraShell shell) {
  return MaterialApp(
    theme: shell == MeloraShell.mobile
        ? MeloraTheme.mobile()
        : MeloraTheme.desktop(),
    home: Scaffold(body: child),
  );
}

const Widget _artwork = SizedBox(width: 64, height: 64);

TrackListDownloadSummary _summary({
  int available = 0,
  int downloading = 0,
  int queued = 0,
  int needsPick = 0,
  int failed = 0,
  int cancelled = 0,
}) {
  return TrackListDownloadSummary(
    total: available + downloading + queued + needsPick + failed + cancelled,
    available: available,
    downloading: downloading,
    queued: queued,
    needsPick: needsPick,
    failed: failed,
    cancelled: cancelled,
  );
}

void main() {
  group('variantes de shell', () {
    testWidgets('móvil: 128 px de alto y título de móvil', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const HeroHeader(
            shell: MeloraShell.mobile,
            title: 'Back in Black',
            artwork: _artwork,
          ),
          MeloraShell.mobile,
        ),
      );

      expect(
        tester.getSize(find.byType(HeroHeader)).height,
        AppSpacing.heroHeightMobile,
      );
      final Text title = tester.widget<Text>(find.text('Back in Black'));
      expect(
        title.style!.fontSize,
        AppTypography.screenTitle(MeloraShell.mobile).fontSize,
      );
    });

    testWidgets('desktop: 196 px de alto y título de hasta 46 px', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const HeroHeader(
            shell: MeloraShell.desktop,
            title: 'Back in Black',
            artwork: _artwork,
          ),
          MeloraShell.desktop,
        ),
      );

      expect(
        tester.getSize(find.byType(HeroHeader)).height,
        AppSpacing.heroHeightDesktop,
      );
      final Text title = tester.widget<Text>(find.text('Back in Black'));
      expect(title.style!.fontSize, AppTypography.heroDesktop.fontSize);
    });
  });

  testWidgets('los botones recibidos como parámetro se pintan', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const HeroHeader(
          shell: MeloraShell.mobile,
          title: 'Back in Black',
          artwork: _artwork,
          actions: <Widget>[
            Text('Play'),
            Text('Shuffle'),
            Text('Download all'),
          ],
        ),
        MeloraShell.mobile,
      ),
    );

    expect(find.text('Play'), findsOneWidget);
    expect(find.text('Shuffle'), findsOneWidget);
    expect(find.text('Download all'), findsOneWidget);
  });

  group('resumen agregado de descargas', () {
    testWidgets('solo muestra los contadores distintos de cero', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          HeroHeader(
            shell: MeloraShell.mobile,
            title: 'Back in Black',
            artwork: _artwork,
            downloadSummary: _summary(available: 4, downloading: 1, queued: 1),
          ),
          MeloraShell.mobile,
        ),
      );

      expect(
        find.text('4 On your server · 1 Downloading · 1 Queued'),
        findsOneWidget,
      );
      expect(find.textContaining('Needs your pick'), findsNothing);
      expect(find.textContaining('Failed'), findsNothing);
      expect(find.textContaining('Cancelled'), findsNothing);
    });

    group('con el español activo', () {
      setUp(() => AppCatalog.activate(AppLocale.spanish));
      tearDown(() => AppCatalog.activate(AppLocale.english));

      Future<void> pumpSummary(
        WidgetTester tester,
        TrackListDownloadSummary summary,
      ) => tester.pumpWidget(
        _wrap(
          HeroHeader(
            shell: MeloraShell.mobile,
            title: 'Back in Black',
            artwork: _artwork,
            downloadSummary: summary,
          ),
          MeloraShell.mobile,
        ),
      );

      testWidgets('una sola pista por estado: singular concordado', (
        WidgetTester tester,
      ) async {
        await pumpSummary(
          tester,
          _summary(
            available: 1,
            downloading: 1,
            queued: 1,
            needsPick: 1,
            failed: 1,
            cancelled: 1,
          ),
        );

        expect(
          find.text(
            '1 en tu servidor · 1 descargando · 1 en cola · '
            '1 por elegir · 1 fallida · 1 cancelada',
          ),
          findsOneWidget,
        );
      });

      testWidgets('el chip de la tarjeta de estado usa la misma frase', (
        WidgetTester tester,
      ) async {
        await tester.pumpWidget(
          _wrap(
            const Column(
              children: <Widget>[
                StateCountChip(availability: Availability.failed, count: 3),
                StateCountChip(
                  availability: Availability.notAvailable,
                  count: 1,
                ),
              ],
            ),
            MeloraShell.mobile,
          ),
        );

        expect(find.text('3 fallidas'), findsOneWidget);
        expect(find.text('1 no está en tu servidor'), findsOneWidget);
      });

      testWidgets('varias pistas por estado: plural concordado', (
        WidgetTester tester,
      ) async {
        await pumpSummary(
          tester,
          _summary(
            available: 4,
            downloading: 2,
            queued: 3,
            needsPick: 2,
            failed: 3,
            cancelled: 2,
          ),
        );

        expect(
          find.text(
            '4 en tu servidor · 2 descargando · 3 en cola · '
            '2 por elegir · 3 fallidas · 2 canceladas',
          ),
          findsOneWidget,
        );
        expect(find.textContaining('Falló'), findsNothing);
        expect(find.textContaining('Elige una versión'), findsNothing);
      });
    });

    testWidgets('no pinta ninguna línea cuando todos los contadores son cero', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          HeroHeader(
            shell: MeloraShell.mobile,
            title: 'Back in Black',
            artwork: _artwork,
            downloadSummary: _summary(),
          ),
          MeloraShell.mobile,
        ),
      );

      expect(
        find.textContaining(
          AppStrings.availabilityLabel(
            Availability.available,
            MeloraShell.mobile,
          ),
        ),
        findsNothing,
      );
    });
  });
}
