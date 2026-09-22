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

      final String expectedLine = <String>[
        '4 ${AppStrings.availabilityLabel(Availability.available, MeloraShell.mobile)}',
        '1 ${AppStrings.availabilityLabel(Availability.downloading, MeloraShell.mobile)}',
        '1 ${AppStrings.availabilityLabel(Availability.queued, MeloraShell.mobile)}',
      ].join(AppStrings.downloadBarSegmentSeparator);

      expect(find.text(expectedLine), findsOneWidget);
      expect(
        find.textContaining(
          AppStrings.availabilityLabel(
            Availability.needsPick,
            MeloraShell.mobile,
          ),
        ),
        findsNothing,
      );
      expect(
        find.textContaining(
          AppStrings.availabilityLabel(Availability.failed, MeloraShell.mobile),
        ),
        findsNothing,
      );
      expect(
        find.textContaining(AppStrings.downloadSummaryCancelledLabel),
        findsNothing,
      );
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
