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
    expect(find.textContaining('ETA 1'), findsNothing);
    expect(find.text('1.9 MB / 10.5 MB · — · ETA —'), findsOneWidget);
  });

  testWidgets('en postprocessing con bytes repetidos no salen guiones', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(
        const DownloadBar(
          progress: DownloadProgress(
            percent: 1,
            phase: 'postprocessing',
            downloadedBytes: 10000000,
            totalBytes: 10000000,
          ),
        ),
      ),
    );

    expect(find.textContaining('—'), findsNothing);
    expect(find.textContaining('ETA'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('sin tamaño (fase indeterminada) no inventa guiones', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      _wrap(const DownloadBar(progress: DownloadProgress(percent: 0.2))),
    );

    expect(find.textContaining('—'), findsNothing);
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

    testWidgets('con reduceMotion queda quieta pero con el tramo visible', (
      WidgetTester tester,
    ) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(reduceMotion: true);
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );
      await tester.pumpWidget(
        _wrap(
          const SizedBox(
            width: 300,
            child: DownloadBar(progress: DownloadProgress()),
          ),
        ),
      );
      expect(tester.hasRunningAnimations, isFalse);
      final Rect rect = _segmentRect(tester);
      expect(rect.width, greaterThan(0));
      expect(rect.left, greaterThan(0));
      expect(rect.right, lessThan(300));
    });

    testWidgets('el tramo cambia de sentido y no teletransporta', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const SizedBox(
            width: 300,
            child: DownloadBar(progress: DownloadProgress()),
          ),
        ),
      );
      final List<double> lefts = <double>[_segmentRect(tester).left];
      for (int i = 0; i < 100; i++) {
        await tester.pump(const Duration(milliseconds: 50));
        lefts.add(_segmentRect(tester).left);
      }
      // Cinco segundos cubren varias idas y vueltas de 1,1 s.
      const double maxLeft = 300 * 0.6;
      expect(lefts.reduce((a, b) => a > b ? a : b), closeTo(maxLeft, 8));
      expect(lefts.reduce((a, b) => a < b ? a : b), closeTo(0, 8));
      int directionChanges = 0;
      for (int i = 2; i < lefts.length; i++) {
        final double before = lefts[i - 1] - lefts[i - 2];
        final double now = lefts[i] - lefts[i - 1];
        if (before * now < 0) directionChanges++;
      }
      expect(directionChanges, greaterThanOrEqualTo(3));
      // Un salto del borde derecho al izquierdo movería ~180 px de golpe.
      for (int i = 1; i < lefts.length; i++) {
        expect((lefts[i] - lefts[i - 1]).abs(), lessThan(60));
      }
      await tester.pumpWidget(const SizedBox());
    });
  });
}

Rect _segmentRect(WidgetTester tester) {
  final CustomPaint paint = tester.widget(
    find.descendant(
      of: find.byType(DownloadProgressBar),
      matching: find.byType(CustomPaint),
    ),
  );
  final Size size = tester.getSize(find.byType(DownloadProgressBar));
  return (paint.painter! as dynamic).segmentRect(size) as Rect;
}
