// Pruebas de `DownloadBar` (bloque B4a): solo dibuja los campos que el
// progreso realmente trae.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/ui/download_bar.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  );
}

void main() {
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

    expect(find.byType(LinearProgressIndicator), findsOneWidget);
    expect(find.textContaining('4.2 MB'), findsOneWidget);
    expect(find.textContaining('10.0 MB'), findsOneWidget);
    expect(find.textContaining('0.5 MB/s'), findsOneWidget);
    expect(find.textContaining('0:11 left'), findsOneWidget);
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

    expect(find.byType(LinearProgressIndicator), findsOneWidget);
    expect(find.textContaining('1.9 MB'), findsOneWidget);
    expect(find.textContaining('MB/s'), findsNothing);
    expect(find.textContaining('left'), findsNothing);
  });

  testWidgets('con progreso nulo el widget no dibuja nada', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_wrap(const DownloadBar(progress: null)));

    expect(find.byType(LinearProgressIndicator), findsNothing);
    expect(find.byType(Text), findsNothing);
  });
}
