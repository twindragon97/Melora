// W-C (M21 C3, `m21-lastfm-link.md` §4.2-§4.3 y §5): la tarjeta de Last.fm en
// sus siete estados, en móvil y en escritorio. Contra un repositorio falso y un
// lanzador falso: no hay red ni navegador.

import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/lastfm_status_response.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

const String _manageAppsUrl = 'https://www.last.fm/settings/applications';

const LastFmStatus _linkedWithManage = LastFmStatus(
  linkState: LastFmLinkState.linked,
  username: 'joel',
  readiness: PersonalizationReadiness.insufficient,
  manageAppsUrl: _manageAppsUrl,
);

class _ReduceMotion implements ui.AccessibilityFeatures {
  const _ReduceMotion();

  @override
  bool get reduceMotion => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => false;
}

class _Harness {
  _Harness(this.tester, this.shell);

  final WidgetTester tester;
  final MeloraShell shell;
  final FakeLastFmRepository repository = FakeLastFmRepository();
  final List<Uri> opened = <Uri>[];
  bool launcherResult = true;

  Future<void> pump({bool disableAnimations = false}) async {
    FakeSignedInSession.userId = 'user-a';
    final bool isDesktop = shell == MeloraShell.desktop;
    tester.view.physicalSize = isDesktop
        ? const Size(1400, 900)
        : const Size(412, 915);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(shell),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          lastFmRepositoryProvider.overrideWithValue(repository),
          systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
            opened.add(url);
            return launcherResult;
          }),
        ],
        child: MaterialApp(
          theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
          builder: (BuildContext context, Widget? child) => MediaQuery(
            data: MediaQuery.of(
              context,
            ).copyWith(disableAnimations: disableAnimations),
            child: child!,
          ),
          home: const Scaffold(body: LastFmScreen()),
        ),
      ),
    );
    await settle();
  }

  /// Deja correr las lecturas pendientes sin esperar a animaciones infinitas.
  Future<void> settle() async {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  Future<void> showing(LastFmStatus status, {bool disableAnimations = false}) {
    repository.onStatus = () async => LastFmSuccess<LastFmStatus>(status);
    return pump(disableAnimations: disableAnimations);
  }

  Future<void> tap(String text) async {
    await tester.tap(find.text(text).last);
    await tester.pump();
  }
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('tarjeta de Last.fm en ${shell.name}', () {
      late _Harness h;

      Finder text(String value) => find.text(value);

      testWidgets('notConfigured: usuario, sin acceso a ajustes', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(
          const LastFmStatus(
            linkState: LastFmLinkState.notConfigured,
            readiness: PersonalizationReadiness.insufficient,
            instance: LastFmInstance(isConfigured: false),
          ),
        );

        expect(text(AppStrings.lastFmNotConfiguredTitle), findsOneWidget);
        expect(text(AppStrings.lastFmNotConfiguredUserSub), findsOneWidget);
        expect(text(AppStrings.lastFmConnect), findsOneWidget);
        await h.tap(AppStrings.lastFmConnect);
        expect(h.repository.calls, isNot(contains('startLink')));
      });

      testWidgets('notConfigured: a quien administra se le dice qué falta', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(
          const LastFmStatus(
            linkState: LastFmLinkState.notConfigured,
            readiness: PersonalizationReadiness.insufficient,
            instance: LastFmInstance(
              isConfigured: false,
              missingSettings: <String>['MELORA_LASTFM_API_KEY'],
            ),
          ),
        );

        expect(
          text(AppStrings.lastFmNotConfiguredAdminSub('MELORA_LASTFM_API_KEY')),
          findsOneWidget,
        );
        expect(text(AppStrings.lastFmNotConfiguredUserSub), findsNothing);
      });

      testWidgets('notLinked: Connect, ventajas «Coming soon», sin scrobbles', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(lastFmNotLinkedStatus);

        expect(text(AppStrings.lastFmConnectTitle), findsOneWidget);
        expect(text(AppStrings.lastFmConnectSub), findsOneWidget);
        expect(text(AppStrings.lastFmConnect), findsOneWidget);
        expect(text(AppStrings.lastFmPerkScrobbling), findsOneWidget);
        expect(text(AppStrings.lastFmPerkRecommendations), findsOneWidget);
        expect(text(AppStrings.lastFmPerkLovedTracks), findsOneWidget);
        expect(text(AppStrings.lastFmComingSoon), findsOneWidget);
        expect(find.textContaining('Recently scrobbled'), findsNothing);
        expect(
          find.textContaining('scrobbled', findRichText: true),
          findsNothing,
        );
        expect(text(AppStrings.lastFmPoweredBy), findsOneWidget);
      });

      testWidgets('notLinked + lastFailure: aviso persistente, Connect y OK', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(
          const LastFmStatus(
            linkState: LastFmLinkState.notLinked,
            readiness: PersonalizationReadiness.insufficient,
            lastFailure: LastFmLinkFailure.alreadyLinkedElsewhere,
          ),
        );

        expect(text(AppStrings.lastFmFailureAlreadyLinked), findsOneWidget);
        expect(text(AppStrings.lastFmConnect), findsOneWidget);
        expect(text(AppStrings.lastFmDismiss), findsOneWidget);

        await h.tap(AppStrings.lastFmDismiss);
        await h.settle();
        expect(h.repository.calls, contains('cancelPending'));
      });

      testWidgets('pending: espera en la tarjeta con sus tres botones', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(lastFmPendingStatus());

        expect(text(AppStrings.lastFmWaitingTitle), findsOneWidget);
        expect(find.textContaining('Expires at'), findsOneWidget);
        expect(text(AppStrings.lastFmIAuthorized), findsOneWidget);
        expect(text(AppStrings.lastFmOpenAgain), findsOneWidget);
        expect(text(AppStrings.lastFmCancelLink), findsOneWidget);
        // Una espera gira: no se parece a una pausa ni a un fallo.
        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
      });

      testWidgets('linked: «Connected as» y Disconnect', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(lastFmLinkedStatus);

        expect(text(AppStrings.lastFmConnectedAs('joel')), findsOneWidget);
        expect(text(AppStrings.lastFmConnectedSub), findsOneWidget);
        expect(text(AppStrings.lastFmDisconnect), findsOneWidget);
        // Scrobbling y recomendaciones funcionan; sólo «Loved tracks» sigue
        // en «Coming soon».
        expect(text(AppStrings.lastFmComingSoon), findsOneWidget);
        expect(find.textContaining('scrobbled'), findsNothing);
      });

      testWidgets('ventajas: scrobbling verde sólo con linked', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        const Color green = AppColors.success;
        Color? colorOf(String label) =>
            tester.widget<Text>(find.text(label)).style?.color;

        await h.showing(lastFmLinkedStatus);
        expect(colorOf(AppStrings.lastFmPerkScrobbling), green);
        expect(colorOf(AppStrings.lastFmPerkRecommendations), green);
        expect(colorOf(AppStrings.lastFmPerkLovedTracks), isNot(green));
        // El estado también llega al lector de pantalla, no sólo por color.
        expect(
          find.bySemanticsLabel('${AppStrings.lastFmPerkScrobbling}, on'),
          findsOneWidget,
        );
        expect(
          find.bySemanticsLabel('${AppStrings.lastFmPerkRecommendations}, on'),
          findsOneWidget,
        );
        expect(
          find.bySemanticsLabel(
            '${AppStrings.lastFmPerkLovedTracks}, Coming soon',
          ),
          findsOneWidget,
        );
      });

      for (final (String, LastFmStatus) other in <(String, LastFmStatus)>[
        ('notLinked', lastFmNotLinkedStatus),
        ('authError', lastFmAuthErrorStatus),
        ('pending', lastFmPendingStatus()),
      ]) {
        testWidgets('ventajas: scrobbling atenuado con ${other.$1}', (
          WidgetTester tester,
        ) async {
          h = _Harness(tester, shell);
          await h.showing(other.$2);

          expect(
            tester
                .widget<Text>(find.text(AppStrings.lastFmPerkScrobbling))
                .style
                ?.color,
            isNot(AppColors.success),
          );
          expect(
            find.bySemanticsLabel('${AppStrings.lastFmPerkScrobbling}, off'),
            findsOneWidget,
          );
          expect(text(AppStrings.lastFmComingSoon), findsOneWidget);
          expect(
            tester
                .widget<Text>(find.text(AppStrings.lastFmPerkRecommendations))
                .style
                ?.color,
            isNot(AppColors.success),
          );
          expect(
            find.bySemanticsLabel(
              '${AppStrings.lastFmPerkRecommendations}, off',
            ),
            findsOneWidget,
          );
        });
      }

      testWidgets('authError: Reconnect y Disconnect', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(lastFmAuthErrorStatus);

        expect(text(AppStrings.lastFmAuthErrorTitle), findsOneWidget);
        expect(text(AppStrings.lastFmReconnect), findsOneWidget);
        expect(text(AppStrings.lastFmDisconnect), findsOneWidget);
      });

      testWidgets('Reconnect inicia el vínculo sin desvincular antes', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.repository.onStartLink = () async =>
            LastFmSuccess<LastFmStatus>(lastFmPendingStatus());
        await h.showing(lastFmAuthErrorStatus);

        await h.tap(AppStrings.lastFmReconnect);
        await h.settle();

        expect(h.repository.calls, contains('startLink'));
        expect(h.repository.calls, isNot(contains('unlink')));
        expect(h.opened, hasLength(1));
        expect(text(AppStrings.lastFmWaitingTitle), findsOneWidget);
      });

      testWidgets('cargando no es error; si falla, «Try again»', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> reading =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onStatus = () => reading.future;
        await h.pump();

        expect(text(AppStrings.lastFmLoadingTitle), findsOneWidget);
        expect(text(AppStrings.lastFmUnknownTitle), findsNothing);
        expect(text(AppStrings.lastFmTryAgain), findsNothing);
        expect(text(AppStrings.lastFmConnect), findsNothing);

        reading.complete(
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.network),
        );
        await h.settle();

        expect(text(AppStrings.lastFmUnknownTitle), findsOneWidget);
        expect(text(AppStrings.lastFmTryAgain), findsOneWidget);
        expect(text(AppStrings.lastFmLoadingTitle), findsNothing);

        // «Try again» vuelve a «cargando» al instante, no a un fallo parado.
        final Completer<LastFmResult<LastFmStatus>> second =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onStatus = () => second.future;
        await h.tap(AppStrings.lastFmTryAgain);
        expect(text(AppStrings.lastFmLoadingTitle), findsOneWidget);
        expect(text(AppStrings.lastFmUnknownTitle), findsNothing);

        second.complete(
          const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus),
        );
        await h.settle();
        expect(text(AppStrings.lastFmConnect), findsOneWidget);
      });

      testWidgets(
        '«I\'ve authorized» sin autorización: mensaje en la tarjeta',
        (WidgetTester tester) async {
          h = _Harness(tester, shell);
          h.repository.onConfirm = () async =>
              LastFmSuccess<LastFmStatus>(lastFmPendingStatus());
          await h.showing(lastFmPendingStatus());

          await h.tap(AppStrings.lastFmIAuthorized);
          await h.settle();

          expect(h.repository.calls, contains('confirmLink'));
          expect(text(AppStrings.lastFmNotAuthorizedYet), findsOneWidget);
          // Sigue en la espera, con sus botones.
          expect(text(AppStrings.lastFmWaitingTitle), findsOneWidget);
          expect(text(AppStrings.lastFmIAuthorized), findsOneWidget);
        },
      );

      testWidgets('el botón responde al instante y no admite doble pulsación', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> confirming =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onConfirm = () => confirming.future;
        await h.showing(lastFmPendingStatus());
        h.repository.calls.clear();

        await tester.tap(find.text(AppStrings.lastFmIAuthorized));
        await tester.pump(const Duration(milliseconds: 100));

        expect(text(AppStrings.lastFmChecking), findsOneWidget);
        expect(text(AppStrings.lastFmIAuthorized), findsNothing);
        // Los otros botones también quedan deshabilitados.
        await h.tap(AppStrings.lastFmCancelLink);
        await h.tap(AppStrings.lastFmChecking);
        expect(h.repository.calls, <String>['confirmLink']);

        confirming.complete(
          const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus),
        );
        await h.settle();
        // Pasa sola a «Connected as».
        expect(text(AppStrings.lastFmConnectedAs('joel')), findsOneWidget);
        expect(text(AppStrings.lastFmWaitingTitle), findsNothing);
      });

      testWidgets('con la confirmación silenciosa en curso la tarjeta se ve '
          'ocupada y Cancel no queda sin respuesta', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> confirming =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onConfirm = () => confirming.future;
        await h.showing(lastFmPendingStatus());
        h.repository.calls.clear();

        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        );
        unawaited(
          container
              .read(lastFmControllerProvider.notifier)
              .confirm(isSilent: true),
        );
        await tester.pump(const Duration(milliseconds: 100));

        // Mismo estado ocupado que con el botón.
        expect(text(AppStrings.lastFmChecking), findsOneWidget);
        expect(text(AppStrings.lastFmIAuthorized), findsNothing);
        await h.tap(AppStrings.lastFmCancelLink);
        expect(h.repository.calls, <String>['confirmLink']);
        expect(text(AppStrings.lastFmChecking), findsOneWidget);

        confirming.complete(LastFmSuccess<LastFmStatus>(lastFmPendingStatus()));
        await h.settle();
        expect(text(AppStrings.lastFmIAuthorized), findsOneWidget);
        expect(text(AppStrings.lastFmChecking), findsNothing);
      });

      testWidgets('si la confirmación silenciosa lanza, la tarjeta vuelve a '
          '«I\'ve authorized» y la marca se apaga', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.repository.onConfirm = () async => throw StateError('boom');
        await h.showing(lastFmPendingStatus());

        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        );
        Object? thrown;
        try {
          await container
              .read(lastFmControllerProvider.notifier)
              .confirm(isSilent: true);
        } catch (error) {
          thrown = error;
        }
        await h.settle();

        expect(thrown, isA<StateError>());
        expect(container.read(lastFmSilentCheckProvider), isFalse);
        expect(text(AppStrings.lastFmIAuthorized), findsOneWidget);
        expect(text(AppStrings.lastFmChecking), findsNothing);
      });

      testWidgets('cerrar sesión con la silenciosa en vuelo deja la marca '
          'apagada', (WidgetTester tester) async {
        h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> confirming =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onConfirm = () => confirming.future;
        await h.showing(lastFmPendingStatus());

        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        );
        unawaited(
          container
              .read(lastFmControllerProvider.notifier)
              .confirm(isSilent: true),
        );
        await tester.pump(const Duration(milliseconds: 100));
        expect(container.read(lastFmSilentCheckProvider), isTrue);

        (container.read(sessionControllerProvider.notifier)
                as FakeSignedInSession)
            .signInAs(null);
        await h.settle();
        expect(container.read(lastFmSilentCheckProvider), isFalse);

        // La respuesta tardía de la sesión anterior no la vuelve a encender.
        confirming.complete(LastFmSuccess<LastFmStatus>(lastFmPendingStatus()));
        await h.settle();
        expect(container.read(lastFmSilentCheckProvider), isFalse);
      });

      testWidgets('Connect abre la autorización en el navegador', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.repository.onStartLink = () async =>
            LastFmSuccess<LastFmStatus>(lastFmPendingStatus());
        await h.showing(lastFmNotLinkedStatus);

        await h.tap(AppStrings.lastFmConnect);
        await h.settle();

        expect(h.opened.single.host, 'www.last.fm');
        expect(text(AppStrings.lastFmWaitingTitle), findsOneWidget);
      });

      testWidgets('URL que no es de Last.fm: no se abre y se dice', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.repository.onStartLink = () async => LastFmSuccess<LastFmStatus>(
          lastFmPendingStatus(url: 'https://evil.example/api/auth/?t=1'),
        );
        await h.showing(lastFmNotLinkedStatus);

        await h.tap(AppStrings.lastFmConnect);
        await h.settle();

        expect(h.opened, isEmpty);
        expect(text(AppStrings.lastFmUrlRejected), findsOneWidget);
        expect(text(AppStrings.lastFmOpenAgain), findsOneWidget);
      });

      testWidgets('sin navegador: aviso persistente y «Copy link»', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.launcherResult = false;
        h.repository.onStartLink = () async =>
            LastFmSuccess<LastFmStatus>(lastFmPendingStatus());
        await h.showing(lastFmNotLinkedStatus);

        await h.tap(AppStrings.lastFmConnect);
        await h.settle();

        expect(text(AppStrings.lastFmNotOpened), findsOneWidget);
        expect(text(AppStrings.lastFmCopyLink), findsOneWidget);
        expect(text(AppStrings.lastFmOpenAgain), findsOneWidget);
      });

      testWidgets('Copy link copia la URL que falló, no la de autorización', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.launcherResult = false;
        final List<String> copied = <String>[];
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          (MethodCall call) async {
            if (call.method == 'Clipboard.setData') {
              copied.add((call.arguments as Map)['text'] as String);
            }
            return null;
          },
        );
        addTearDown(
          () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
            SystemChannels.platform,
            null,
          ),
        );
        await h.showing(lastFmPendingStatus());

        await h.tap(AppStrings.lastFmPoweredBy);
        await h.settle();
        await h.tap(AppStrings.lastFmCopyLink);
        await h.settle();

        expect(copied, <String>['https://www.last.fm/']);
        expect(text(AppStrings.lastFmLinkCopied), findsOneWidget);
      });

      testWidgets('«Manage apps» de la hoja avisa si no se pudo abrir', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.launcherResult = false;
        // Forma literal del contrato (m21-lastfm-link.md §1.1), por el parser.
        await h.showing(
          parseLastFmStatus(<String, dynamic>{
            'state': 'linked',
            'username': 'joel',
            'linked_at': '2026-10-01T10:00:00Z',
            'pending': null,
            'last_failure': null,
            'instance': <String, dynamic>{
              'state': 'configured',
              'missing_settings': null,
            },
            'manage_apps_url': _manageAppsUrl,
          }),
        );

        await h.tap(AppStrings.lastFmDisconnect);
        await h.settle();
        expect(text(AppStrings.lastFmDisconnectConfirmTitle), findsOneWidget);
        await h.tap(AppStrings.lastFmManageApps);
        await h.settle();

        expect(h.opened.single.toString(), _manageAppsUrl);
        // La hoja ya no tapa la tarjeta: el aviso se ve y ofrece «Copy link».
        expect(text(AppStrings.lastFmDisconnectConfirmTitle), findsNothing);
        expect(text(AppStrings.lastFmNotOpened), findsOneWidget);
        expect(text(AppStrings.lastFmCopyLink), findsOneWidget);
      });

      testWidgets('un error con código dice su texto en la tarjeta', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        h.repository.onStartLink = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.unavailable);
        await h.showing(lastFmNotLinkedStatus);

        await h.tap(AppStrings.lastFmConnect);
        await h.settle();

        expect(text(AppStrings.lastFmErrorUnavailable), findsOneWidget);
        // Y el botón vuelve a poder pulsarse.
        expect(text(AppStrings.lastFmConnect), findsOneWidget);
      });

      testWidgets('Disconnect pide confirmación con el texto de D-66', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(_linkedWithManage);

        await h.tap(AppStrings.lastFmDisconnect);
        await h.settle();

        expect(h.repository.calls, isNot(contains('unlink')));
        expect(text(AppStrings.lastFmDisconnectConfirmTitle), findsOneWidget);
        // Lectura correcta sin `scrobbling`: el texto de D-66, exacto y sin
        // frase añadida (M22 §9.4).
        expect(
          find.text(AppStrings.lastFmDisconnectConfirmBody),
          findsOneWidget,
        );
        expect(find.textContaining('Access revoked'), findsNothing);
        expect(text(AppStrings.lastFmManageApps), findsOneWidget);

        // Enlace a la página de aplicaciones, con el lanzador de C2.
        await h.tap(AppStrings.lastFmManageApps);
        expect(h.opened.single.toString(), _manageAppsUrl);
        expect(h.repository.calls, isNot(contains('unlink')));
      });

      testWidgets('cancelar la confirmación no desvincula', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(_linkedWithManage);

        await h.tap(AppStrings.lastFmDisconnect);
        await h.settle();
        await h.tap(AppStrings.cancel);
        await h.settle();

        expect(h.repository.calls, isNot(contains('unlink')));
        expect(text(AppStrings.lastFmConnectedAs('joel')), findsOneWidget);
        expect(text(AppStrings.lastFmDisconnectConfirmTitle), findsNothing);
      });

      testWidgets('confirmar desvincula y ofrece «Manage apps on Last.fm»', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(_linkedWithManage);

        await h.tap(AppStrings.lastFmDisconnect);
        await h.settle();
        // Los dos «Disconnect» (tarjeta y confirmación): el último es el de la
        // confirmación.
        h.repository.onStatus = () async =>
            const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);
        await h.tap(AppStrings.lastFmDisconnect);
        await h.settle();

        expect(h.repository.calls, contains('unlink'));
        expect(text(AppStrings.lastFmConnectTitle), findsOneWidget);
        expect(text(AppStrings.lastFmDisconnectedNotice), findsOneWidget);
        expect(text(AppStrings.lastFmManageApps), findsOneWidget);
      });

      testWidgets('con movimiento reducido la espera se queda quieta', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        tester.platformDispatcher.accessibilityFeaturesTestValue =
            const _ReduceMotion();
        addTearDown(
          tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
        );
        await h.showing(lastFmPendingStatus());

        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.byIcon(Icons.hourglass_top_rounded), findsOneWidget);
        expect(text(AppStrings.lastFmWaitingTitle), findsOneWidget);
        expect(find.textContaining('Expires at'), findsOneWidget);
      });

      testWidgets('con disableAnimations la espera se queda quieta', (
        WidgetTester tester,
      ) async {
        h = _Harness(tester, shell);
        await h.showing(lastFmPendingStatus(), disableAnimations: true);

        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.byIcon(Icons.hourglass_top_rounded), findsOneWidget);
        expect(text(AppStrings.lastFmWaitingTitle), findsOneWidget);
      });
    });
  }
}
