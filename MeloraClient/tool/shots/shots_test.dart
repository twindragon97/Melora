// Capturas de verificación visual de MeloraClient, renderizadas por el motor
// de pruebas de Flutter con las fuentes reales. No toca el escritorio del
// usuario: no abre ventanas ni mueve el ratón.
//
// No forma parte de la suite (`test/`): se lanza a mano.
//
//   flutter test tool/shots/shots_test.dart \
//     --dart-define=SHELL=desktop \
//     --dart-define=OUT=C:/ruta/de/salida \
//     --dart-define=SCRIPT="size:1440,900~go:/home~shot:home~tap:Search~shot:search"
//
// Pasos del SCRIPT, separados por `~` (`|` rompe `flutter.bat`):
//   size:W,H        tamaño lógico de la ventana
//   go:/ruta        navega con el router real
//   shot:NOMBRE     guarda OUT/NOMBRE.png
//   tap:Texto       pulsa el primer widget con ese texto
//   tapat:X,Y       pulsa en esas coordenadas
//   hover:X,Y       mueve el puntero (estados de hover)
//   type:Texto      escribe en el primer campo de texto visible
//   wait:MS         avanza el reloj
//   scroll:X,Y,DY   arrastra desde X,Y hacia arriba DY píxeles (baja la página)
//   signout         cierra la sesión (para capturar las pantallas de acceso)
//   play:ID         reproduce una pista por id
//   lastfm          vincula Last.fm con la personalización lista

import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/desktop_router.dart';
import 'package:melora_client/app/routing/mobile_router.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../../test/support/fake_auth_repository.dart';
import '../../test/support/fake_handshake_repository.dart';
import '../../test/support/fake_lastfm_repository.dart';

const String _shell = String.fromEnvironment('SHELL', defaultValue: 'desktop');
const String _out = String.fromEnvironment('OUT');
const String _script = String.fromEnvironment('SCRIPT');
const String _iconFont = String.fromEnvironment(
  'ICONS',
  defaultValue:
      r'C:\Users\Joel\FlutterSdk\flutter\bin\cache\artifacts\material_fonts\materialicons-regular.otf',
);

Future<void> _loadFonts() async {
  final FontLoader jakarta = FontLoader('PlusJakartaSans');
  for (final FileSystemEntity file in Directory('assets/fonts').listSync()) {
    if (file.path.endsWith('.ttf')) {
      final Uint8List bytes = File(file.path).readAsBytesSync();
      jakarta.addFont(Future<ByteData>.value(ByteData.view(bytes.buffer)));
    }
  }
  await jakarta.load();
  final FontLoader icons = FontLoader('MaterialIcons');
  final Uint8List iconBytes = File(_iconFont).readAsBytesSync();
  icons.addFont(Future<ByteData>.value(ByteData.view(iconBytes.buffer)));
  await icons.load();
}

void main() {
  testWidgets('capturas', (WidgetTester tester) async {
    await tester.runAsync(_loadFonts);
    const bool desktop = _shell == 'desktop';
    final GoRouter router = desktop
        ? buildDesktopRouter()
        : buildMobileRouter();
    final ProviderContainer container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(
          desktop ? MeloraShell.desktop : MeloraShell.mobile,
        ),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        lastFmRepositoryProvider.overrideWithValue(
          FakeLastFmRepository()
            ..onStatus = () async =>
                const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus),
        ),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
      ],
    );
    // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3).
    await container
        .read(sessionControllerProvider.notifier)
        .connect('https://melora.test');
    await container
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: 'joel',
          password: 'irrelevant-password',
          rememberDevice: true,
        );

    final GlobalKey boundaryKey = GlobalKey();
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = desktop
        ? const Size(1440, 900)
        : const Size(412, 915);
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: RepaintBoundary(
          key: boundaryKey,
          child: MaterialApp.router(
            debugShowCheckedModeBanner: false,
            theme: desktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
            routerConfig: router,
          ),
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 3));

    for (final String step in _script.split('~')) {
      if (step.trim().isEmpty) {
        continue;
      }
      final int colon = step.indexOf(':');
      final String command = colon < 0 ? step : step.substring(0, colon);
      final String arg = colon < 0 ? '' : step.substring(colon + 1);
      switch (command) {
        case 'size':
          final List<double> wh = arg.split(',').map(double.parse).toList();
          tester.view.physicalSize = Size(wh[0], wh[1]);
          await tester.pump();
        case 'go':
          router.go(arg);
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 400));
        case 'tap':
          await tester.tap(
            find.text(arg).hitTestable().first,
            warnIfMissed: false,
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 400));
        case 'tapat':
          final List<double> xy = arg.split(',').map(double.parse).toList();
          await tester.tapAt(Offset(xy[0], xy[1]));
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 400));
        case 'hover':
          final List<double> xy = arg.split(',').map(double.parse).toList();
          final TestGesture gesture = await tester.createGesture(
            kind: PointerDeviceKind.mouse,
          );
          await gesture.addPointer(location: Offset(xy[0], xy[1]));
          await tester.pump(const Duration(milliseconds: 200));
        case 'type':
          await tester.enterText(
            find.byType(EditableText).hitTestable().first,
            arg,
          );
          await tester.pump(const Duration(milliseconds: 400));
        case 'scroll':
          final List<double> v = arg.split(',').map(double.parse).toList();
          await tester.dragFrom(Offset(v[0], v[1]), Offset(0, -v[2]));
          await tester.pump(const Duration(milliseconds: 300));
        case 'wait':
          await tester.pump(Duration(milliseconds: int.parse(arg)));
        case 'signout':
          container.read(sessionControllerProvider.notifier).signOut();
          await tester.pump();
        case 'play':
          container.read(queueControllerProvider.notifier).setQueue(<String>[
            arg,
          ], fromLabel: 'Back in Black');
          container.read(playbackControllerProvider.notifier).playTrack(arg);
          await tester.pump(const Duration(milliseconds: 200));
        case 'lastfm':
          final LastFmController lastFm = container.read(
            lastFmControllerProvider.notifier,
          );
          await tester.runAsync(lastFm.refresh);
          // Herramienta de capturas: fuerza las señales como una prueba.
          // ignore: invalid_use_of_visible_for_testing_member
          lastFm.setReadiness(PersonalizationReadiness.ready);
          await tester.pump(const Duration(milliseconds: 200));
        case 'shot':
          // Tiempo real para que se decodifiquen las imágenes (el logo).
          await tester.runAsync(
            () => Future<void>.delayed(const Duration(milliseconds: 300)),
          );
          await tester.pump(const Duration(milliseconds: 100));
          await tester.runAsync(() async {
            final RenderRepaintBoundary boundary =
                boundaryKey.currentContext!.findRenderObject()!
                    as RenderRepaintBoundary;
            final ui.Image image = await boundary.toImage();
            final ByteData? png = await image.toByteData(
              format: ui.ImageByteFormat.png,
            );
            File('$_out/$arg.png').writeAsBytesSync(png!.buffer.asUint8List());
          });
        default:
          throw ArgumentError('Paso desconocido: $step');
      }
    }
    // Deja que se vacíen los temporizadores de las animaciones.
    await tester.pumpWidget(const SizedBox.shrink());
    container.dispose();
  });
}
