// Pruebas de `LastFmController` (M21 C2, `m21-lastfm-link.md` §1 y §4): lee el
// estado del servidor, abre la autorización sólo en Last.fm y descarta lo que
// llega de otra sesión. Contra un repositorio falso; no se abre ningún
// navegador. Al final, el D-15 heredado de M0: vincular y desvincular
// invalidan los providers derivados.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/lastfm_recent_controller.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_lastfm_repository.dart';
import '../support/fake_signed_in_session.dart';

const String _authorizeUrl = 'https://www.last.fm/api/auth/?api_key=k&token=t';

Future<void> _settle() => Future<void>.delayed(Duration.zero);

void main() {
  late ProviderContainer container;
  late FakeLastFmRepository repository;
  late List<Uri> opened;
  late bool launcherResult;
  late int mixesBuilds;
  late int recommendationsBuilds;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    repository = FakeLastFmRepository();
    opened = <Uri>[];
    mixesBuilds = 0;
    recommendationsBuilds = 0;
    launcherResult = true;
    container = ProviderContainer(
      overrides: [
        mixesProvider.overrideWith((Ref ref) async {
          mixesBuilds++;
          return const <MixSummary>[];
        }),
        homeRecommendationsProvider.overrideWith((Ref ref) async {
          recommendationsBuilds++;
          return HomeRecommendations.empty;
        }),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        lastFmRepositoryProvider.overrideWithValue(repository),
        systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
          opened.add(url);
          return launcherResult;
        }),
      ],
    );
    addTearDown(container.dispose);
  });

  LastFmController controller() =>
      container.read(lastFmControllerProvider.notifier);
  LastFmStatus status() => container.read(lastFmControllerProvider);

  /// Construye el controlador y deja que termine la lectura inicial.
  Future<void> loaded(LastFmStatus serverStatus) async {
    repository.onStatus = () async => LastFmSuccess<LastFmStatus>(serverStatus);
    container.read(lastFmControllerProvider);
    await _settle();
    repository.calls.clear();
  }

  group('estado', () {
    test('al construirse lee el estado del servidor', () async {
      repository.onStatus = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus);
      expect(status().linkState, LastFmLinkState.unknown);

      await _settle();

      expect(status().linkState, LastFmLinkState.linked);
      expect(status().username, 'joel');
      expect(repository.calls, <String>['status']);
    });

    test('sin sesión no pregunta al servidor', () async {
      FakeSignedInSession.userId = null;
      container.read(lastFmControllerProvider);
      await _settle();
      expect(repository.calls, isEmpty);
      expect(status().linkState, LastFmLinkState.unknown);
    });

    test('si la lectura falla y ya había estado, lo conserva', () async {
      await loaded(lastFmLinkedStatus);
      repository.onStatus = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);

      await controller().refresh();

      expect(status().linkState, LastFmLinkState.linked);
    });

    test('una lectura superada por otra espera a la que la superó', () async {
      await loaded(lastFmNotLinkedStatus);
      final List<Completer<LastFmResult<LastFmStatus>>> replies =
          <Completer<LastFmResult<LastFmStatus>>>[];
      repository.onStatus = () {
        final Completer<LastFmResult<LastFmStatus>> reply =
            Completer<LastFmResult<LastFmStatus>>();
        replies.add(reply);
        return reply.future;
      };

      final Future<bool> first = controller().refresh();
      final Future<bool> second = controller().refresh();
      await _settle();
      expect(replies, hasLength(2));

      // La primera responde antes y con otro valor: no se aplica.
      replies[0].complete(
        const LastFmSuccess<LastFmStatus>(lastFmAuthErrorStatus),
      );
      await _settle();
      var firstDone = false;
      unawaited(first.then((_) => firstDone = true));
      await _settle();
      expect(firstDone, isFalse);

      replies[1].complete(
        const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus),
      );

      expect(await first, isTrue);
      expect(status().linkState, LastFmLinkState.linked);
      expect(await second, isTrue);
    });
  });

  group('link', () {
    test('inicia el vínculo y abre la URL en el navegador', () async {
      await loaded(lastFmNotLinkedStatus);
      repository.onStartLink = () async =>
          LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

      final LastFmActionResult result = await controller().link();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(status().linkState, LastFmLinkState.pending);
      expect(opened, <Uri>[Uri.parse(_authorizeUrl)]);
    });

    test('una URL que no es de Last.fm no se abre', () async {
      await loaded(lastFmNotLinkedStatus);
      repository.onStartLink = () async => LastFmSuccess<LastFmStatus>(
        lastFmPendingStatus(url: 'https://evil.example.com/api/auth/?t=1'),
      );

      final LastFmActionResult result = await controller().link();

      expect(result.outcome, LastFmActionOutcome.urlRejected);
      expect(opened, isEmpty);
    });

    test('si el sistema no puede abrirla, lo dice', () async {
      await loaded(lastFmNotLinkedStatus);
      launcherResult = false;
      repository.onStartLink = () async =>
          LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

      final LastFmActionResult result = await controller().link();

      expect(result.outcome, LastFmActionOutcome.notOpened);
    });

    test('un error del servidor se devuelve con su código', () async {
      await loaded(lastFmNotLinkedStatus);
      repository.onStartLink = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.notConfigured);

      final LastFmActionResult result = await controller().link();

      expect(result.outcome, LastFmActionOutcome.failed);
      expect(result.errorCode, LastFmErrorCode.notConfigured);
      expect(opened, isEmpty);
    });

    test(
      '«Reconnect» desde auth_error pide el vínculo sin desvincular',
      () async {
        await loaded(lastFmAuthErrorStatus);
        repository.onStartLink = () async =>
            LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

        await controller().link();

        expect(repository.calls, <String>['startLink']);
        expect(status().linkState, LastFmLinkState.pending);
      },
    );

    test('mientras una acción está en curso, otra se descarta', () async {
      await loaded(lastFmNotLinkedStatus);
      final Completer<LastFmResult<LastFmStatus>> reply =
          Completer<LastFmResult<LastFmStatus>>();
      repository.onStartLink = () => reply.future;

      final Future<LastFmActionResult> first = controller().link();
      final LastFmActionResult second = await controller().link();
      reply.complete(LastFmSuccess<LastFmStatus>(lastFmPendingStatus()));
      await first;

      expect(second.outcome, LastFmActionOutcome.discarded);
      expect(repository.calls, <String>['startLink']);
    });

    test('«Open again» reabre la misma URL', () async {
      await loaded(lastFmPendingStatus());

      final LastFmActionResult result = await controller().openAuthorization();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(opened, <Uri>[Uri.parse(_authorizeUrl)]);
    });
  });

  group('confirm', () {
    test('vinculada: el estado pasa a linked', () async {
      await loaded(lastFmPendingStatus());
      repository.onConfirm = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus);

      final LastFmActionResult result = await controller().confirm();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(status().linkState, LastFmLinkState.linked);
    });

    test('Last.fm aún no autorizó: sigue pending y avisa', () async {
      await loaded(lastFmPendingStatus());
      repository.onConfirm = () async =>
          LastFmSuccess<LastFmStatus>(lastFmPendingStatus());

      final LastFmActionResult result = await controller().confirm();

      expect(result.outcome, LastFmActionOutcome.notAuthorizedYet);
      expect(status().linkState, LastFmLinkState.pending);
    });

    test('sin pendiente (404): falla y relee el estado', () async {
      await loaded(lastFmPendingStatus());
      repository.onConfirm = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.noPending);
      repository.onStatus = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);

      final LastFmActionResult result = await controller().confirm();
      await _settle();

      expect(result.errorCode, LastFmErrorCode.noPending);
      expect(repository.calls, <String>['confirmLink', 'status']);
      expect(status().linkState, LastFmLinkState.notLinked);
    });
  });

  group('cancelar y desvincular', () {
    test('cancelar borra el pendiente y relee el estado', () async {
      await loaded(lastFmPendingStatus());
      repository.onStatus = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);

      final LastFmActionResult result = await controller().cancelPending();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(repository.calls, <String>['cancelPending', 'status']);
      expect(status().linkState, LastFmLinkState.notLinked);
    });

    test('desvincular borra el vínculo y relee el estado', () async {
      await loaded(lastFmLinkedStatus);
      repository.onStatus = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);

      final LastFmActionResult result = await controller().unlink();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(repository.calls, <String>['unlink', 'status']);
      expect(status().linkState, LastFmLinkState.notLinked);
    });

    test(
      'desvincular apaga la marca de fallo de «Recently scrobbled»',
      () async {
        await loaded(lastFmLinkedStatus);
        container
            .read(lastFmRecentReadFailedProvider.notifier)
            .set(hasFailed: true);
        repository.onStatus = () async =>
            const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);

        await controller().unlink();

        expect(container.read(lastFmRecentReadFailedProvider), isFalse);
      },
    );

    test('DELETE bien y relectura mal: desvincular no deja «linked»', () async {
      await loaded(lastFmLinkedStatus);
      repository.onStatus = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);

      final LastFmActionResult result = await controller().unlink();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(repository.calls, <String>['unlink', 'status']);
      expect(status().linkState, LastFmLinkState.notLinked);
      expect(status().username, isNull);
    });

    test('DELETE bien y relectura mal: cancelar quita el pendiente', () async {
      await loaded(lastFmPendingStatus());
      repository.onStatus = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);

      final LastFmActionResult result = await controller().cancelPending();

      expect(result.outcome, LastFmActionOutcome.done);
      expect(status().linkState, LastFmLinkState.notLinked);
      expect(status().pending, isNull);
    });

    test('notOpened lleva la URL que no se pudo abrir', () async {
      await loaded(lastFmPendingStatus());
      launcherResult = false;

      final LastFmActionResult result = await controller().openUrl(
        'https://www.last.fm/',
      );

      expect(result.outcome, LastFmActionOutcome.notOpened);
      expect(result.failedUrl, 'https://www.last.fm/');
    });

    test('si el DELETE falla, el estado no cambia', () async {
      await loaded(lastFmLinkedStatus);
      repository.onUnlink = () async =>
          const LastFmFailure<void>(LastFmErrorCode.network);

      final LastFmActionResult result = await controller().unlink();

      expect(result.errorCode, LastFmErrorCode.network);
      expect(repository.calls, <String>['unlink']);
      expect(status().linkState, LastFmLinkState.linked);
    });
  });

  group('sesión', () {
    test('la respuesta de otra sesión se descarta', () async {
      await loaded(lastFmNotLinkedStatus);
      final Completer<LastFmResult<LastFmStatus>> reply =
          Completer<LastFmResult<LastFmStatus>>();
      repository.onStartLink = () => reply.future;

      final Future<LastFmActionResult> pending = controller().link();
      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      reply.complete(LastFmSuccess<LastFmStatus>(lastFmPendingStatus()));
      final LastFmActionResult result = await pending;

      expect(result.outcome, LastFmActionOutcome.discarded);
      // Leerlo reconstruye el controlador para el usuario nuevo.
      status();
      await _settle();
      expect(status().linkState, LastFmLinkState.notLinked);
      expect(opened, isEmpty);
    });

    test('la lectura de otra sesión se descarta', () async {
      final Completer<LastFmResult<LastFmStatus>> reply =
          Completer<LastFmResult<LastFmStatus>>();
      repository.onStatus = () => reply.future;
      final List<LastFmLinkState> seen = <LastFmLinkState>[];
      container.listen(
        lastFmControllerProvider,
        (LastFmStatus? _, LastFmStatus next) => seen.add(next.linkState),
      );
      await _settle();

      // Para quien entra después, el servidor dice «no vinculado».
      repository.onStatus = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);
      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      reply.complete(const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus));
      await _settle();
      await _settle();

      expect(seen, isNot(contains(LastFmLinkState.linked)));
      expect(status().linkState, LastFmLinkState.notLinked);
    });
  });

  group('derivados (D-14, D-15, D-49)', () {
    test('sin vincular, mixes y recomendaciones están vacíos', () async {
      await loaded(lastFmNotLinkedStatus);
      expect(
        (await container.read(homeRecommendationsProvider.future)).quickPicks,
        isEmpty,
      );
    });

    test('un cambio de preparación invalida los mixes y las recomendaciones '
        'del servidor (D-15)', () async {
      await loaded(lastFmLinkedStatus);
      await container.read(mixesProvider.future);
      await container.read(homeRecommendationsProvider.future);
      expect(mixesBuilds, 1);
      expect(recommendationsBuilds, 1);

      controller().setReadiness(PersonalizationReadiness.ready);
      await container.read(mixesProvider.future);
      await container.read(homeRecommendationsProvider.future);

      expect(mixesBuilds, 2);
      expect(recommendationsBuilds, 2);
    });

    test('con ready no se enseña ninguna maqueta (M23a)', () async {
      await loaded(lastFmLinkedStatus);
      controller().setReadiness(PersonalizationReadiness.ready);
      expect(
        (await container.read(homeRecommendationsProvider.future)).quickPicks,
        isEmpty,
      );
    });

    test('al desvincular, la preparación vuelve a insufficient sin '
        'reiniciar (A5)', () async {
      await loaded(lastFmLinkedStatus);
      controller().setReadiness(PersonalizationReadiness.warming);
      repository.onStatus = () async =>
          const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);
      await controller().unlink();
      expect(status().linkState, LastFmLinkState.notLinked);
      expect(status().readiness, PersonalizationReadiness.insufficient);
    });

    test('si tras desvincular la relectura falla, no queda el warming '
        'anterior', () async {
      await loaded(lastFmLinkedStatus);
      controller().setReadiness(PersonalizationReadiness.warming);
      repository.onStatus = () async =>
          const LastFmFailure<LastFmStatus>(LastFmErrorCode.network);
      await controller().unlink();
      expect(status().linkState, LastFmLinkState.notLinked);
      expect(status().readiness, PersonalizationReadiness.insufficient);
    });

    test(
      'vinculado con señales insuficientes o warming, no hay mixes',
      () async {
        await loaded(lastFmLinkedStatus);
        controller().setReadiness(PersonalizationReadiness.warming);
        expect(
          (await container.read(homeRecommendationsProvider.future)).quickPicks,
          isEmpty,
        );
      },
    );
  });

  group('isLastFmUrl', () {
    test('sólo https://www.last.fm/', () {
      expect(isLastFmUrl('https://www.last.fm/api/auth/?token=t'), isTrue);
      expect(isLastFmUrl('https://www.last.fm/settings/applications'), isTrue);
      expect(isLastFmUrl('http://www.last.fm/api/auth'), isFalse);
      expect(isLastFmUrl('https://last.fm/api/auth'), isFalse);
      expect(isLastFmUrl('https://www.last.fm.evil.com/api/auth'), isFalse);
      expect(isLastFmUrl('https://evil.com/https://www.last.fm/'), isFalse);
      expect(isLastFmUrl('https://www.last.fm'), isFalse);
      expect(isLastFmUrl('javascript:alert(1)'), isFalse);
    });
  });
}
