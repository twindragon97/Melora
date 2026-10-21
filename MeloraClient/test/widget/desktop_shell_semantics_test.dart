// El puente de accesibilidad de Windows revienta con
// `accessibility_bridge.cc(114) Failed to update ui::AXTree` en cuanto se
// cambia de pantalla (Settings, Library) con un lector de pantalla enganchado.
// Medido con `debugDumpSemanticsTree()`: el `Focus(autofocus: true)` que
// envuelve todo el shell de escritorio (`desktop_shell.dart`) fusionaba hacia
// sí mismo los textos y el tooltip de la barra de reproducción, y además
// terminaba parentando el nodo de la ruta (`scopesRoute`) -- un nodo de
// control no debe parentar la ruta. Esta prueba afirma la forma del árbol en
// vez de limitarse a que no haya excepciones.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/desktop_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/quiet_downloads_sync.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/fake_record_store.dart';

Future<void> _loadFonts() async {
  final FontLoader jakarta = FontLoader('PlusJakartaSans');
  for (final FileSystemEntity file in Directory('assets/fonts').listSync()) {
    if (!file.path.endsWith('.ttf')) {
      continue;
    }
    final Uint8List bytes = File(file.path).readAsBytesSync();
    jakarta.addFont(Future<ByteData>.value(ByteData.view(bytes.buffer)));
  }
  await jakarta.load();
}

/// Todos los nodos del árbol de semántica, en preorden.
List<SemanticsNode> _flatten(SemanticsNode root) {
  final List<SemanticsNode> nodes = <SemanticsNode>[];
  void visit(SemanticsNode node) {
    nodes.add(node);
    node.visitChildren((SemanticsNode child) {
      visit(child);
      return true;
    });
  }

  visit(root);
  return nodes;
}

/// Si algún ancestro (subiendo por `.parent`) de [node] cumple [test].
bool _hasAncestorWhere(SemanticsNode node, bool Function(SemanticsNode) test) {
  SemanticsNode? cursor = node.parent;
  while (cursor != null) {
    if (test(cursor)) {
      return true;
    }
    cursor = cursor.parent;
  }
  return false;
}

void main() {
  setUpAll(_loadFonts);

  Future<GoRouter> pumpDesktopApp(WidgetTester tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1440, 900);
    addTearDown(tester.view.reset);

    final ProviderContainer container = ProviderContainer(
      overrides: [
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      ],
    );
    addTearDown(container.dispose);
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

    final GoRouter router = buildDesktopRouter();
    addTearDown(router.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          theme: MeloraTheme.desktop(),
          routerConfig: router,
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 3));
    return router;
  }

  testWidgets(
    'el nodo de la ruta no cuelga del nodo de la barra de reproduccion, '
    'y la barra tiene su propio nodo',
    (WidgetTester tester) async {
      final SemanticsHandle semanticsHandle = tester.ensureSemantics();

      final GoRouter router = await pumpDesktopApp(tester);
      // Medido: Home no dispara el árbol malformado; Settings y Library sí.
      router.go(Routes.library);
      await tester.pumpAndSettle();

      // `pipelineOwner` está obsoleto y su aviso propone `rootPipelineOwner`.
      // **Medido: ahí `semanticsOwner` es `null`** en una prueba de widget
      // (`Null check operator used on a null value`), porque el árbol de
      // semántica cuelga del propietario de la vista, no del raíz. Así que se
      // conserva la API obsoleta a propósito, con el aviso silenciado en esta
      // línea y no en el fichero, para que el día que exista un reemplazo que
      // funcione aquí esto vuelva a salir en `analyze`.
      final SemanticsNode root = tester
          .binding
          // ignore: deprecated_member_use
          .pipelineOwner
          .semanticsOwner!
          .rootSemanticsNode!;
      final List<SemanticsNode> nodes = _flatten(root);

      bool labelHas(SemanticsNode node, String needle) =>
          node.getSemanticsData().attributedLabel.string.contains(needle);
      bool labelIs(SemanticsNode node, String value) =>
          node.getSemanticsData().attributedLabel.string == value;
      bool isPlaybackBarNode(SemanticsNode node) =>
          labelHas(node, AppStrings.playerNothingPlaying) ||
          labelIs(node, AppStrings.actionPlay);

      final List<SemanticsNode> routeNodes = nodes
          .where(
            (SemanticsNode node) =>
                node.getSemanticsData().flagsCollection.scopesRoute,
          )
          .toList();
      expect(
        routeNodes,
        isNotEmpty,
        reason: 'la pagina deberia anotar un nodo scopesRoute',
      );

      for (final SemanticsNode routeNode in routeNodes) {
        expect(
          isPlaybackBarNode(routeNode) ||
              _hasAncestorWhere(routeNode, isPlaybackBarNode),
          isFalse,
          reason:
              'el nodo scopesRoute no puede colgar de -- ni ser -- un nodo '
              'de control de la barra de reproduccion (id ${routeNode.id})',
        );
      }

      final SemanticsNode playButtonNode = nodes.firstWhere(
        (SemanticsNode node) => labelIs(node, AppStrings.actionPlay),
        orElse: () => throw TestFailure(
          'el boton de play deberia tener un nodo de semantica con '
          'etiqueta "${AppStrings.actionPlay}"',
        ),
      );
      expect(
        labelHas(playButtonNode, AppStrings.playerNothingPlaying),
        isFalse,
        reason:
            'el texto del panel "Now playing" no deberia fundirse en el '
            'nodo del boton de play',
      );

      semanticsHandle.dispose();
    },
  );

  testWidgets(
    'cada control de icono de la shell conserva su nombre accesible tras '
    'retirar el Tooltip visual (flutter/flutter#182444: la biseca del '
    'owner midió que envolver con Semantics(container: true) no bastaba y '
    'que quitar el Tooltip sí; AccessibleLabel pasa el mismo texto a '
    'Semantics.label para no cambiar un árbol roto por una interfaz muda)',
    (WidgetTester tester) async {
      final SemanticsHandle semanticsHandle = tester.ensureSemantics();

      final GoRouter router = await pumpDesktopApp(tester);
      router.go(Routes.library);
      await tester.pumpAndSettle();

      final SemanticsNode root = tester
          .binding
          // ignore: deprecated_member_use
          .pipelineOwner
          .semanticsOwner!
          .rootSemanticsNode!;
      final List<SemanticsNode> nodes = _flatten(root);

      bool labelIs(SemanticsNode node, String value) =>
          node.getSemanticsData().attributedLabel.string == value;

      // Sólo los controles que de verdad están en el árbol en Library a
      // 1440x900 sin interacción: los botones centrales de la barra de
      // reproducción y de volumen no dependen de que haya una pista sonando,
      // y el de ocultar el panel derecho siempre está montado. `actionPlay`
      // (estado inicial "Play") ya lo comprueba la prueba anterior.
      // `desktop_title_bar.dart`, `desktop_sidebar.dart` (botón de crear
      // playlist) y el corazón de "me gusta" quedan fuera de esta lista
      // porque no aportan un nodo de semántica en este escenario, o
      // dependen de una pista cargada; no hay nada que afirmar aquí sobre
      // ellos. `desktop_queue_panel.dart` necesita una cola no vacía, que
      // tampoco es el estado por defecto.
      const Map<String, String> labelByShellFile = <String, String>{
        'desktop_right_panel.dart (hide panel)': AppStrings.desktopHidePanel,
        'desktop_playback_bar.dart (shuffle)': AppStrings.albumShuffle,
        'desktop_playback_bar.dart (previous)': AppStrings.playerPrevious,
        'desktop_playback_bar.dart (next)': AppStrings.playerNext,
        'desktop_playback_bar.dart (repeat)': AppStrings.playerRepeat,
        'desktop_playback_bar.dart (queue)': AppStrings.playerQueue,
        'desktop_playback_bar.dart (mute)': AppStrings.desktopMute,
      };

      for (final MapEntry<String, String> entry in labelByShellFile.entries) {
        expect(
          nodes.any((SemanticsNode node) => labelIs(node, entry.value)),
          isTrue,
          reason:
              '${entry.key}: no se encontró un nodo de semántica con '
              'etiqueta "${entry.value}" -- el control debería seguir '
              'anunciando su nombre a un lector de pantalla aunque ya no '
              'tenga Tooltip visual',
        );
      }

      semanticsHandle.dispose();
    },
  );
}
