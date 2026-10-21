// Pruebas de `DownloadBar` (bloque B4a): solo dibuja los campos que el
// progreso realmente trae.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/ui/download_bar.dart';
import 'package:melora_client/ui/download_progress_bar.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  );
}

void main() {
  _addProgressBarGroup();
  testWidgets('con progreso completo se ven los tres datos', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const DownloadBar(
          progress: DownloadProgress(
            percent: 0.42,
            downloadedBytes: 4200000,
            totalBytes: 10000000,
            bytesPerSecond: 512000,
            etaSeconds: 11,
          ),
        ),
      ),
    );

    expect(find.byType(FractionallySizedBox), findsOneWidget);
    expect(find.textContaining('4.2 MB'), findsOneWidget);
    expect(find.textContaining('10.0 MB'), findsOneWidget);
    expect(find.textContaining('0.5 MB/s'), findsOneWidget);
    expect(find.textContaining('ETA 11s'), findsOneWidget);
  });

  testWidgets('con bytesPerSecond y etaSeconds nulos esos textos no aparecen', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const DownloadBar(
          progress: DownloadProgress(
            percent: 0.18,
            downloadedBytes: 1900000,
            totalBytes: 10500000,
          ),
        ),
      ),
    );

    expect(find.byType(FractionallySizedBox), findsOneWidget);
    expect(find.textContaining('1.9 MB'), findsOneWidget);
    expect(find.textContaining('MB/s'), findsNothing);
    expect(find.textContaining('ETA'), findsNothing);
  });

  testWidgets('con progreso nulo el widget no dibuja nada', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_wrap(const DownloadBar(progress: null)));

    expect(find.byType(FractionallySizedBox), findsNothing);
    expect(find.byType(Text), findsNothing);
  });

  // Regresión: `FractionallySizedBox` centra por defecto y la barra crecía
  // desde el centro hacia los dos lados.
  testWidgets('el relleno crece desde el borde izquierdo', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const SizedBox(
          width: 300,
          child: DownloadBar(progress: DownloadProgress(percent: 0.25)),
        ),
      ),
    );

    final Finder bar = find.byType(FractionallySizedBox);
    final Finder fill = find.descendant(
      of: bar,
      matching: find.byType(DecoratedBox),
    );
    expect(tester.getTopLeft(fill).dx, tester.getTopLeft(bar).dx);
    expect(tester.getSize(fill).width, closeTo(75, 0.01));
  });
}

void _expectIndeterminate(WidgetTester tester) {
  final DownloadProgressBar bar = tester.widget(
    find.byType(DownloadProgressBar),
  );
  expect(bar.fraction, isNull);
}

void _addProgressBarGroup() {
  group('criterio unico de barra en filas de listas (I2)', () {
    testWidgets('postprocessing con percent 100 es indeterminada', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const DownloadBar(
            progress: DownloadProgress(percent: 1, phase: 'postprocessing'),
          ),
        ),
      );
      _expectIndeterminate(tester);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('fetching con percent 0,42 es determinada', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const DownloadBar(
            progress: DownloadProgress(percent: 0.42, phase: 'fetching'),
          ),
        ),
      );
      final DownloadProgressBar bar = tester.widget(
        find.byType(DownloadProgressBar),
      );
      expect(bar.fraction, closeTo(0.42, 1e-9));
    });
  });

  group('barra indeterminada', () {
    testWidgets('anima y no hace layout por fotograma', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(const DownloadBar(progress: DownloadProgress())),
      );
      expect(tester.hasRunningAnimations, isTrue);
      expect(find.byType(FractionallySizedBox), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('con animaciones desactivadas queda quieta', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        MediaQuery(
          data: const MediaQueryData(disableAnimations: true),
          child: _wrap(const DownloadBar(progress: DownloadProgress())),
        ),
      );
      expect(tester.hasRunningAnimations, isFalse);
    });
  });
}
