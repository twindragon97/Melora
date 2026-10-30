// W-1 (M22 C3, `m22-scrobbling.md` §9.2, §9.3 y §9.7): la línea de estado de
// scrobbling de la tarjeta de Last.fm y el reintento, en móvil y en escritorio.
// Las filas salen de `parseLastFmStatus` con la forma literal de §2.1.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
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

/// Cuerpo de `GET /api/v1/me/integrations/lastfm` (§2.1), tal como lo emite el
/// servidor.
Map<String, dynamic> _body({
  String state = 'linked',
  int unconfirmed = 3,
  int discarded = 1,
  int undelivered = 5,
}) => <String, dynamic>{
  'state': state,
  'username': 'joel_rocks',
  'linked_at': '2026-10-30T10:00:00Z',
  'pending': null,
  'last_failure': null,
  'instance': <String, dynamic>{
    'state': 'configured',
    'missing_settings': null,
  },
  'manage_apps_url': 'https://www.last.fm/settings/applications',
  'scrobbling': <String, dynamic>{
    'unconfirmed': unconfirmed,
    'discarded': discarded,
    'undelivered': undelivered,
  },
};

LastFmResult<LastFmStatus> _ok(Map<String, dynamic> body) =>
    LastFmSuccess<LastFmStatus>(parseLastFmStatus(body));

class _Harness {
  _Harness(this.tester, this.shell);

  final WidgetTester tester;
  final MeloraShell shell;
  final FakeLastFmRepository repository = FakeLastFmRepository();
  final List<String> announcements = <String>[];

  Future<void> pump(
    Map<String, dynamic> body, {
    bool disableAnimations = false,
  }) async {
    FakeSignedInSession.userId = 'user-a';
    repository.onStatus = () async => _ok(body);
    final bool isDesktop = shell == MeloraShell.desktop;
    tester.view.physicalSize = isDesktop
        ? const Size(1400, 900)
        : const Size(412, 915);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<dynamic>(
      SystemChannels.accessibility,
      (dynamic message) async {
        if (message is Map && message['type'] == 'announce') {
          announcements.add(
            (message['data'] as Map<dynamic, dynamic>)['message'] as String,
          );
        }
      },
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger
          .setMockDecodedMessageHandler<dynamic>(
            SystemChannels.accessibility,
            null,
          ),
    );
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(shell),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          lastFmRepositoryProvider.overrideWithValue(repository),
          systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
            return true;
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
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
  }

  /// Pulsa «Retry», confirma en la hoja y deja el reintento en vuelo.
  Future<void> startRetry() async {
    await tester.tap(find.text(AppStrings.lastFmRetry));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    await tester.tap(find.text(AppStrings.lastFmRetryAnyway));
    await tester.pump();
  }
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('línea de scrobbling en ${shell.name}', () {
      testWidgets('plural: N sin confirmar con Retry y N descartados', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());

        expect(find.text('3 scrobbles unconfirmed'), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetry), findsOneWidget);
        expect(find.text('1 discarded'), findsOneWidget);
        expect(find.bySemanticsLabel('1 scrobble discarded'), findsOneWidget);
        expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
      });

      testWidgets('singular y descartados en plural', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body(unconfirmed: 1, discarded: 2));

        expect(find.text('1 scrobble unconfirmed'), findsOneWidget);
        expect(find.text('2 discarded'), findsOneWidget);
        expect(find.bySemanticsLabel('2 scrobbles discarded'), findsOneWidget);
      });

      testWidgets('con recuentos a 0 no hay línea ni mención a pending', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body(unconfirmed: 0, discarded: 0, undelivered: 7));

        expect(find.textContaining('unconfirmed'), findsNothing);
        expect(find.textContaining('discarded'), findsNothing);
        expect(find.textContaining('pending'), findsNothing);
        expect(find.text(AppStrings.lastFmRetry), findsNothing);
      });

      testWidgets('auth_error: sin Retry, con descartados', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body(state: 'auth_error'));

        expect(find.text('3 scrobbles unconfirmed'), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetry), findsNothing);
        expect(find.text('1 discarded'), findsOneWidget);
      });

      testWidgets('not_linked con scrobbling nulo: sin línea', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        final Map<String, dynamic> body = _body(state: 'not_linked')
          ..['scrobbling'] = null;
        await h.pump(body);

        expect(find.textContaining('unconfirmed'), findsNothing);
      });

      testWidgets('Retry abre el aviso antes de reintentar', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());

        await tester.tap(find.text(AppStrings.lastFmRetry));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));

        expect(find.text('Retry 3 scrobbles?'), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetryBody), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetryAnyway), findsOneWidget);
        expect(find.text(AppStrings.cancel), findsOneWidget);
        expect(h.repository.calls, isNot(contains('retryScrobbles')));

        await tester.tap(find.text(AppStrings.cancel));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));
        expect(h.repository.calls, isNot(contains('retryScrobbles')));
        expect(find.text('Retry 3 scrobbles?'), findsNothing);
      });

      testWidgets('Retry se activa por semántica (lector de pantalla)', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());

        tester.semantics.tap(find.semantics.byLabel(AppStrings.lastFmRetry));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));

        expect(find.text('Retry 3 scrobbles?'), findsOneWidget);
        handle.dispose();
      });

      testWidgets('aviso en singular', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body(unconfirmed: 1));

        await tester.tap(find.text(AppStrings.lastFmRetry));
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));

        expect(find.text('Retry 1 scrobble?'), findsOneWidget);
      });

      testWidgets('Retry anyway: Retrying… al instante, deshabilitado; '
          'correcto => la línea desaparece y se anuncia', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> reply =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onRetryScrobbles = () => reply.future;
        await h.pump(_body());

        await h.startRetry();

        // Sin avanzar el reloj: la respuesta del control es inmediata (R1).
        expect(find.text(AppStrings.lastFmRetrying), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetry), findsNothing);
        expect(h.repository.calls, contains('retryScrobbles'));
        // No optimista: el recuento sigue siendo el del servidor.
        expect(find.text('3 scrobbles unconfirmed'), findsOneWidget);
        // Deshabilitado: pulsarlo no repite la llamada.
        await tester.tap(find.text(AppStrings.lastFmRetrying));
        await tester.pump();
        expect(
          h.repository.calls.where((String c) => c == 'retryScrobbles'),
          hasLength(1),
        );

        reply.complete(_ok(_body(unconfirmed: 0, undelivered: 0)));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));

        expect(find.textContaining('unconfirmed'), findsNothing);
        expect(find.text(AppStrings.lastFmRetrying), findsNothing);
        expect(h.announcements, <String>['3 scrobbles queued to retry']);
        expect(find.text(AppStrings.lastFmRetryFailed), findsNothing);
      });

      testWidgets('fallo: la línea sigue y queda la marca persistente', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onRetryScrobbles = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
        await h.pump(_body());

        await h.startRetry();
        await tester.pump(const Duration(milliseconds: 400));

        expect(find.text(AppStrings.lastFmRetryFailed), findsOneWidget);
        expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);
        expect(find.text('3 scrobbles unconfirmed'), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetry), findsOneWidget);
        expect(h.announcements, isEmpty);

        // Persistente: sigue ahí tras más tiempo.
        await tester.pump(const Duration(seconds: 30));
        expect(find.text(AppStrings.lastFmRetryFailed), findsOneWidget);
      });

      testWidgets('409 lastfm_auth_error: relee y la tarjeta cambia', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onRetryScrobbles = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.authError);
        await h.pump(_body());
        final int readsBefore = h.repository.calls
            .where((String c) => c == 'status')
            .length;
        h.repository.onStatus = () async => _ok(_body(state: 'auth_error'));

        await h.startRetry();
        await tester.pump(const Duration(milliseconds: 400));

        expect(
          h.repository.calls.where((String c) => c == 'status').length,
          readsBefore + 1,
        );
        expect(find.text(AppStrings.lastFmAuthErrorTitle), findsOneWidget);
        expect(find.text(AppStrings.lastFmRetry), findsNothing);
        expect(find.text(AppStrings.lastFmRetryFailed), findsNothing);
      });

      Future<void> reread(_Harness h, WidgetTester tester) async {
        await ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        ).read(lastFmControllerProvider.notifier).refresh();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
      }

      testWidgets('SSE: se anuncia al subir unconfirmed y no al bajar', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());
        expect(h.announcements, isEmpty, reason: 'la primera lectura no avisa');

        h.repository.onStatus = () async => _ok(_body(unconfirmed: 4));
        await reread(h, tester);
        expect(h.announcements, <String>['4 scrobbles unconfirmed']);

        h.repository.onStatus = () async => _ok(_body(unconfirmed: 2));
        await reread(h, tester);
        expect(find.text('2 scrobbles unconfirmed'), findsOneWidget);
        expect(h.announcements, hasLength(1), reason: 'bajar no se anuncia');
      });

      testWidgets('fallo de relectura: aviso persistente y lo último queda', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());
        h.repository.onStatus = () async =>
            const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
        await reread(h, tester);

        expect(find.text(AppStrings.lastFmStatusReadFailed), findsOneWidget);
        expect(find.text(AppStrings.lastFmTryAgain), findsOneWidget);
        expect(find.text('3 scrobbles unconfirmed'), findsOneWidget);

        h.repository.onStatus = () async => _ok(_body(unconfirmed: 2));
        await tester.tap(find.text(AppStrings.lastFmTryAgain));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
        expect(find.text(AppStrings.lastFmStatusReadFailed), findsNothing);
        expect(find.text('2 scrobbles unconfirmed'), findsOneWidget);
      });

      testWidgets('scrobbling nulo tras lectura correcta: sin aviso', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());
        h.repository.onStatus = () async => _ok(_body()..['scrobbling'] = null);
        await reread(h, tester);

        expect(find.text(AppStrings.lastFmStatusReadFailed), findsNothing);
        expect(find.textContaining('unconfirmed'), findsNothing);
      });

      testWidgets('reintento con filas caducadas anuncia sólo las que quedan', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onRetryScrobbles = () async =>
            _ok(_body(unconfirmed: 0, discarded: 2));
        await h.pump(_body());

        await h.startRetry();
        await tester.pump(const Duration(milliseconds: 400));

        expect(h.announcements, contains('2 scrobbles queued to retry'));
      });

      testWidgets('reintento con todas caducadas: sin anuncio de reintento', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        h.repository.onRetryScrobbles = () async =>
            _ok(_body(unconfirmed: 0, discarded: 4));
        await h.pump(_body());

        await h.startRetry();
        await tester.pump(const Duration(milliseconds: 400));

        expect(
          h.announcements.where((String a) => a.contains('queued to retry')),
          isEmpty,
        );
      });

      testWidgets('movimiento reducido: sin indicador, con su texto', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body(), disableAnimations: true);

        await h.startRetry();

        expect(find.text(AppStrings.lastFmRetrying), findsOneWidget);
        expect(find.byType(CircularProgressIndicator), findsNothing);
      });

      testWidgets('con movimiento normal tampoco hay indicador (R6)', (
        WidgetTester tester,
      ) async {
        final _Harness h = _Harness(tester, shell);
        await h.pump(_body());

        await h.startRetry();

        expect(find.text(AppStrings.lastFmRetrying), findsOneWidget);
        expect(find.byType(CircularProgressIndicator), findsNothing);
      });

      testWidgets('una relectura lanzada durante el reintento no pisa su '
          'resultado', (WidgetTester tester) async {
        final _Harness h = _Harness(tester, shell);
        final Completer<LastFmResult<LastFmStatus>> retryReply =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onRetryScrobbles = () => retryReply.future;
        await h.pump(_body());
        await h.startRetry();

        // La relectura sale con el recuento viejo y responde la última.
        final Completer<LastFmResult<LastFmStatus>> staleRead =
            Completer<LastFmResult<LastFmStatus>>();
        h.repository.onStatus = () => staleRead.future;
        final Future<bool> read = ProviderScope.containerOf(
          tester.element(find.byType(LastFmScreen)),
        ).read(lastFmControllerProvider.notifier).refresh();

        retryReply.complete(_ok(_body(unconfirmed: 0, undelivered: 0)));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
        expect(find.textContaining('unconfirmed'), findsNothing);

        staleRead.complete(_ok(_body()));
        expect(await read, isFalse);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));

        expect(find.textContaining('unconfirmed'), findsNothing);
      });
    });
  }
}
