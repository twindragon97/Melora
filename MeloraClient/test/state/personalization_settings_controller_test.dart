// M23a C2: el interruptor «Use my history for recommendations» en el servidor.
// Repositorio real con un adaptador falso de Dio (sin red) y cuerpos con la
// forma literal del contrato: `GET`/`PUT /api/v1/me/personalization/settings`
// con `{"use_listening_history": bool}`.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/personalization_settings_repository.dart';
import 'package:melora_client/state/personalization_settings_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

/// Cada petición espera a que la prueba la conteste.
class _PendingRequest {
  _PendingRequest(this.options);

  final RequestOptions options;
  final Completer<ResponseBody> reply = Completer<ResponseBody>();

  bool get isPut => options.method == 'PUT';

  bool get isAnswered => reply.isCompleted;

  Object? get sentBody => options.data;

  void ok({required bool value}) =>
      _answer(200, <String, dynamic>{'use_listening_history': value});

  void unprocessable() => _answer(422, <String, dynamic>{'code': 'invalid'});

  void networkDown() => reply.completeError(
    DioException(
      requestOptions: options,
      type: DioExceptionType.connectionError,
    ),
  );

  void _answer(int status, Object body) => reply.complete(
    ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    ),
  );
}

class _ScriptedAdapter implements HttpClientAdapter {
  final List<_PendingRequest> requests = <_PendingRequest>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) {
    final _PendingRequest request = _PendingRequest(options);
    requests.add(request);
    return request.reply.future;
  }
}

/// Lee bien (servidor en ON); el primer PUT lanza [thrown], que no es de red.
class _ThrowingRepository implements PersonalizationSettingsRepository {
  _ThrowingRepository(this.thrown);

  final Object thrown;
  int writes = 0;

  @override
  Future<PersonalizationSettingsResult> read({required String baseUrl}) async =>
      const PersonalizationSettingsSuccess(useListeningHistory: true);

  @override
  Future<PersonalizationSettingsResult> write({
    required String baseUrl,
    required bool useListeningHistory,
  }) async {
    writes++;
    if (writes == 1) {
      throw thrown;
    }
    return PersonalizationSettingsSuccess(
      useListeningHistory: useListeningHistory,
    );
  }
}

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  late ProviderContainer container;
  late _ScriptedAdapter adapter;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    adapter = _ScriptedAdapter();
    final Dio dio = Dio(
      BaseOptions(validateStatus: (int? s) => s != null && s < 300),
    )..httpClientAdapter = adapter;
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        personalizationSettingsRepositoryProvider.overrideWithValue(
          DioPersonalizationSettingsRepository(dio),
        ),
      ],
    );
    addTearDown(container.dispose);
  });

  PersonalizationSettingsController controller() =>
      container.read(personalizationSettingsControllerProvider.notifier);
  PersonalizationSettingsState state() =>
      container.read(personalizationSettingsControllerProvider);

  /// Construye el controlador y contesta la lectura inicial.
  Future<void> loaded({required bool serverValue}) async {
    container.read(personalizationSettingsControllerProvider);
    await _settle();
    adapter.requests.single.ok(value: serverValue);
    await _settle();
    adapter.requests.clear();
  }

  group('lectura', () {
    test(
      'al construirse lee el valor del servidor, sin esperar a la UI',
      () async {
        expect(state().useListeningHistory, isNull);
        container.read(personalizationSettingsControllerProvider);
        await _settle();

        final _PendingRequest read = adapter.requests.single;
        expect(read.options.method, 'GET');
        expect(
          read.options.uri.toString(),
          'http://melora.test/api/v1/me/personalization/settings',
        );
        read.ok(value: false);
        await _settle();

        expect(state().useListeningHistory, isFalse);
      },
    );

    test('sin red al abrir no afirma valor, marca el fallo y un reintento '
        'lo arregla', () async {
      container.read(personalizationSettingsControllerProvider);
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();

      expect(state().useListeningHistory, isNull);
      expect(state().hasReadFailed, isTrue);
      expect(state().hasWriteFailed, isFalse);
      expect(container.read(toastControllerProvider).message, isNull);

      adapter.requests.clear();
      unawaited(controller().refresh());
      await _settle();
      expect(state().hasReadFailed, isFalse, reason: 'reintentando, no falla');
      adapter.requests.single.ok(value: false);
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasReadFailed, isFalse);
    });

    test('sin valor confirmado no se puede escribir', () async {
      container.read(personalizationSettingsControllerProvider);
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();
      adapter.requests.clear();

      await controller().set(useListeningHistory: false);

      expect(adapter.requests, isEmpty);
      expect(state().useListeningHistory, isNull);
      expect(state().hasWriteFailed, isFalse);
    });

    test('reabrir relee y ve el cambio hecho en otro aparato', () async {
      await loaded(serverValue: true);

      unawaited(controller().refresh());
      await _settle();
      adapter.requests.single.ok(value: false);
      await _settle();

      expect(state().useListeningHistory, isFalse);
    });

    test(
      'una relectura fallida conserva el valor previo, sin alarma',
      () async {
        await loaded(serverValue: false);

        unawaited(controller().refresh());
        await _settle();
        adapter.requests.single.networkDown();
        await _settle();

        expect(state().useListeningHistory, isFalse);
        expect(state().hasReadFailed, isFalse);
        expect(container.read(toastControllerProvider).message, isNull);
      },
    );

    test('sin sesión no pregunta al servidor', () async {
      FakeSignedInSession.userId = null;
      container.read(personalizationSettingsControllerProvider);
      await _settle();
      expect(adapter.requests, isEmpty);
    });

    test('una lectura anterior a una pulsación no la pisa', () async {
      await loaded(serverValue: true);
      unawaited(controller().refresh());
      await _settle();
      final _PendingRequest read = adapter.requests.single;

      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      read.ok(value: true);
      await _settle();

      expect(state().useListeningHistory, isFalse);
    });
  });

  group('escritura optimista', () {
    test('cambia al instante y envía el cuerpo del contrato', () async {
      await loaded(serverValue: true);

      unawaited(controller().set(useListeningHistory: false));
      // Antes de que el servidor conteste.
      expect(state().useListeningHistory, isFalse);
      await _settle();

      final _PendingRequest write = adapter.requests.single;
      expect(write.isPut, isTrue);
      expect(write.sentBody, <String, dynamic>{'use_listening_history': false});
      write.ok(value: false);
      await _settle();
      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isFalse);
    });

    test(
      'si el servidor rechaza (422), vuelve atrás con marca y aviso',
      () async {
        await loaded(serverValue: true);

        unawaited(controller().set(useListeningHistory: false));
        await _settle();
        adapter.requests.single.unprocessable();
        await _settle();

        expect(state().useListeningHistory, isTrue);
        expect(state().hasWriteFailed, isTrue);
        expect(
          container.read(toastControllerProvider).message,
          isNotNull,
          reason: 'la reversión nunca es silenciosa',
        );
      },
    );

    test('si cae la red, vuelve atrás con marca y aviso', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();
      // Sin respuesta no se sabe si se guardó: la relectura lo aclara.
      adapter.requests.last.ok(value: false);
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isTrue);
      expect(container.read(toastControllerProvider).message, isNotNull);
    });

    test('la siguiente pulsación apaga la marca de fallo', () async {
      await loaded(serverValue: true);
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      adapter.requests.single.unprocessable();
      await _settle();
      expect(state().hasWriteFailed, isTrue);

      unawaited(controller().set(useListeningHistory: false));

      expect(state().hasWriteFailed, isFalse);
    });
  });

  group('escrituras en serie (M23a C3)', () {
    /// Servidor simulado: guarda lo que se le confirma, en el orden en que
    /// se le contesta. Contesta cada ronda al revés (la más nueva primero) y,
    /// si [failFirstAnswered], la primera que contesta falla. Sigue hasta que
    /// no queda nada sin contestar.
    Future<bool> answerInReverse({
      required bool initialServer,
      bool failFirstAnswered = false,
    }) async {
      bool server = initialServer;
      bool failNext = failFirstAnswered;
      for (int round = 0; round < 10; round++) {
        final List<_PendingRequest> open = adapter.requests
            .where((_PendingRequest r) => r.isPut && !r.isAnswered)
            .toList()
            .reversed
            .toList();
        if (open.isEmpty) {
          break;
        }
        for (final _PendingRequest request in open) {
          if (failNext) {
            failNext = false;
            request.unprocessable();
          } else {
            final bool sent =
                (request.sentBody!
                        as Map<String, dynamic>)['use_listening_history']
                    as bool;
            server = sent;
            request.ok(value: sent);
          }
        }
        await _settle();
      }
      return server;
    }

    test(
      'respuestas cruzadas: la interfaz y el servidor acaban iguales',
      () async {
        await loaded(serverValue: true);

        unawaited(controller().set(useListeningHistory: false));
        unawaited(controller().set(useListeningHistory: true));
        await _settle();
        final bool server = await answerInReverse(
          initialServer: true,
          failFirstAnswered: true,
        );

        expect(state().useListeningHistory, server);
      },
    );

    test(
      'llegada desordenada: el servidor guarda la última pulsación',
      () async {
        await loaded(serverValue: true);

        unawaited(controller().set(useListeningHistory: false));
        unawaited(controller().set(useListeningHistory: true));
        await _settle();
        final bool server = await answerInReverse(initialServer: true);

        expect(server, isTrue);
        expect(state().useListeningHistory, isTrue);
      },
    );

    test(
      'la segunda pulsación espera a la primera y sale con su valor',
      () async {
        await loaded(serverValue: true);

        unawaited(controller().set(useListeningHistory: false));
        unawaited(controller().set(useListeningHistory: true));
        await _settle();
        expect(adapter.requests, hasLength(1), reason: 'un solo vuelo');
        expect(
          state().useListeningHistory,
          isTrue,
          reason: 'responde al instante',
        );

        adapter.requests[0].ok(value: false);
        await _settle();
        expect(adapter.requests, hasLength(2));
        expect(adapter.requests[1].sentBody, <String, dynamic>{
          'use_listening_history': true,
        });
        adapter.requests[1].ok(value: true);
        await _settle();

        expect(state().useListeningHistory, isTrue);
        expect(state().hasWriteFailed, isFalse);
      },
    );

    test(
      'la primera falla con otra pendiente: ésta sale y no hay aviso',
      () async {
        await loaded(serverValue: true);

        unawaited(controller().set(useListeningHistory: false));
        unawaited(controller().set(useListeningHistory: true));
        await _settle();
        adapter.requests[0].unprocessable();
        await _settle();

        expect(state().useListeningHistory, isTrue);
        expect(state().hasWriteFailed, isFalse);
        expect(container.read(toastControllerProvider).message, isNull);
      },
    );

    test('una rafaga de pulsaciones cuesta como mucho dos PUT', () async {
      await loaded(serverValue: true);

      for (final bool value in <bool>[false, true, false, true]) {
        unawaited(controller().set(useListeningHistory: value));
      }
      await _settle();
      adapter.requests[0].ok(value: false);
      await _settle();
      if (adapter.requests.length > 1) {
        adapter.requests[1].ok(value: true);
      }
      await _settle();

      expect(
        adapter.requests.where((_PendingRequest r) => r.isPut),
        hasLength(2),
      );
      expect(adapter.requests.last.sentBody, <String, dynamic>{
        'use_listening_history': true,
      });
      expect(state().useListeningHistory, isTrue);
    });

    test('un pendiente igual al guardado no sale', () async {
      await loaded(serverValue: true);

      unawaited(controller().set(useListeningHistory: false));
      unawaited(controller().set(useListeningHistory: true));
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      adapter.requests[0].ok(value: false);
      await _settle();

      expect(adapter.requests, hasLength(1));
      expect(state().useListeningHistory, isFalse);
    });

    test('una lectura vieja no pisa lo confirmado ni el retroceso', () async {
      await loaded(serverValue: true);
      unawaited(controller().refresh());
      await _settle();
      final _PendingRequest oldRead = adapter.requests.single;

      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      adapter.requests[1].ok(value: false);
      await _settle();
      oldRead.ok(value: true);
      await _settle();

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests[2].unprocessable();
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isTrue);
    });

    test(
      'una lectura lanzada durante el vuelo tampoco pisa lo confirmado',
      () async {
        await loaded(serverValue: true);
        unawaited(controller().set(useListeningHistory: false));
        await _settle();
        unawaited(controller().refresh());
        await _settle();

        adapter.requests[0].ok(value: false);
        await _settle();
        adapter.requests[1].ok(value: true);
        await _settle();
        unawaited(controller().set(useListeningHistory: true));
        await _settle();
        adapter.requests[2].unprocessable();
        await _settle();

        expect(state().useListeningHistory, isFalse);
      },
    );

    test('una pendiente de A no sale en la sesión de B', () async {
      await loaded(serverValue: true);
      unawaited(controller().set(useListeningHistory: false));
      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      final _PendingRequest writeOfA = adapter.requests.single;

      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      await _settle();
      writeOfA.ok(value: false);
      await _settle();
      await _settle();

      expect(
        adapter.requests.where((_PendingRequest r) => r.isPut),
        hasLength(1),
      );
    });

    test('si falla la última vuelve al último valor confirmado', () async {
      await loaded(serverValue: true);

      unawaited(controller().set(useListeningHistory: false));
      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests[0].ok(value: false);
      await _settle();
      adapter.requests[1].unprocessable();
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isTrue);
    });
  });

  group('respuesta perdida (M23a C5, M1)', () {
    /// Servidor simulado que guarda cada PUT que le llega. La respuesta del
    /// primer PUT se pierde si [loseFirstPutResponse]: se aplicó, pero el
    /// cliente sólo ve un fallo de red. Devuelve el valor final del servidor.
    Future<bool> serve({
      required bool initialServer,
      bool loseFirstPutResponse = false,
    }) async {
      bool server = initialServer;
      bool loseNext = loseFirstPutResponse;
      for (int round = 0; round < 10; round++) {
        final List<_PendingRequest> open = adapter.requests
            .where((_PendingRequest r) => !r.isAnswered)
            .toList();
        if (open.isEmpty) {
          break;
        }
        for (final _PendingRequest request in open) {
          if (!request.isPut) {
            request.ok(value: server);
            continue;
          }
          server =
              (request.sentBody!
                      as Map<String, dynamic>)['use_listening_history']
                  as bool;
          if (loseNext) {
            loseNext = false;
            request.networkDown();
          } else {
            request.ok(value: server);
          }
        }
        await _settle();
      }
      return server;
    }

    test('A: aplicado y respuesta perdida con una pulsación pendiente '
        'no deja al servidor distinto del control', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      final bool server = await serve(
        initialServer: false,
        loseFirstPutResponse: true,
      );

      expect(server, isFalse, reason: 'el último valor pulsado llegó');
      expect(state().useListeningHistory, server);
      expect(state().hasWriteFailed, isFalse);
    });

    test('B: aplicado y respuesta perdida sin pendiente: manda la relectura, '
        'sin decir que se deshizo', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      final bool server = await serve(
        initialServer: false,
        loseFirstPutResponse: true,
      );

      expect(server, isTrue);
      expect(state().useListeningHistory, isTrue);
      expect(state().hasWriteFailed, isFalse);
      expect(container.read(toastControllerProvider).message, isNull);
    });

    test('no aplicado y respuesta perdida: la relectura lo deshace y es '
        'verdad', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();
      // La relectura de conciliación: el servidor sigue en OFF.
      final _PendingRequest reconcile = adapter.requests.last;
      expect(reconcile.options.method, 'GET');
      reconcile.ok(value: false);
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isTrue);
      expect(
        container.read(toastControllerProvider).message,
        AppStrings.privacyUseHistorySaveFailed,
      );
    });

    test('si la relectura también falla: último confirmado, marca y un texto '
        'que no afirma que se deshizo', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();
      adapter.requests.last.networkDown();
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isTrue);
      expect(state().isWriteOutcomeUnknown, isTrue);
      expect(
        container.read(toastControllerProvider).message,
        AppStrings.privacyUseHistoryOutcomeUnknown,
      );

      // Lo confirmado ya no es fiable: pulsar OFF no se salta el envío.
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      final _PendingRequest retry = adapter.requests.last;
      expect(retry.isPut, isTrue);
      expect(retry.sentBody, <String, dynamic>{'use_listening_history': false});
    });

    test('la relectura de conciliación no repinta sobre una pulsación más '
        'nueva', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();
      final _PendingRequest reconcile = adapter.requests.last;
      unawaited(controller().set(useListeningHistory: false));
      reconcile.ok(value: true);
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().hasWriteFailed, isFalse);
      final _PendingRequest next = adapter.requests.last;
      expect(next.isPut, isTrue);
      expect(next.sentBody, <String, dynamic>{'use_listening_history': false});
    });

    test('un 503 (proxy) no dice que no se guardó: concilia y, si el servidor '
        'ya lo tenía, no hay fallo', () async {
      await loaded(serverValue: false);

      unawaited(controller().set(useListeningHistory: true));
      await _settle();
      adapter.requests.single._answer(503, <String, dynamic>{});
      await _settle();

      expect(adapter.requests, hasLength(2), reason: 'relectura');
      expect(adapter.requests.last.options.method, 'GET');
      adapter.requests.last.ok(value: true);
      await _settle();

      expect(state().useListeningHistory, isTrue);
      expect(state().hasWriteFailed, isFalse);
      expect(container.read(toastControllerProvider).message, isNull);
    });

    test(
      'un 503 con el servidor sin cambiar: la relectura lo deshace',
      () async {
        await loaded(serverValue: false);

        unawaited(controller().set(useListeningHistory: true));
        await _settle();
        adapter.requests.single._answer(503, <String, dynamic>{});
        await _settle();
        adapter.requests.last.ok(value: false);
        await _settle();

        expect(state().useListeningHistory, isFalse);
        expect(state().hasWriteFailed, isTrue);
        expect(state().isWriteOutcomeUnknown, isFalse);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.privacyUseHistorySaveFailed,
        );
      },
    );

    test('un 422 con respuesta sí deshace sin relectura', () async {
      await loaded(serverValue: true);

      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      adapter.requests.single.unprocessable();
      await _settle();

      expect(adapter.requests, hasLength(1), reason: 'sin relectura');
      expect(state().useListeningHistory, isTrue);
      expect(state().hasWriteFailed, isTrue);
      expect(state().isWriteOutcomeUnknown, isFalse);
      expect(
        container.read(toastControllerProvider).message,
        AppStrings.privacyUseHistorySaveFailed,
      );
    });

    /// Deja la duda sin resolver: el PUT de [attempted] y la relectura de
    /// conciliación se quedan sin respuesta.
    Future<void> leaveOutcomeUnknown({required bool attempted}) async {
      await loaded(serverValue: !attempted);
      unawaited(controller().set(useListeningHistory: attempted));
      await _settle();
      adapter.requests.single.networkDown();
      await _settle();
      adapter.requests.last.networkDown();
      await _settle();
      expect(state().isWriteOutcomeUnknown, isTrue);
      adapter.requests.clear();
    }

    test(
      'C6: reabrir y leer el valor intentado apaga la duda y el fallo',
      () async {
        await leaveOutcomeUnknown(attempted: true);

        unawaited(controller().refresh());
        await _settle();
        adapter.requests.single.ok(value: true);
        await _settle();

        expect(state().useListeningHistory, isTrue);
        expect(state().isWriteOutcomeUnknown, isFalse);
        expect(state().hasWriteFailed, isFalse);
      },
    );

    test('C6: reabrir y leer otro valor apaga la duda y deja la marca de '
        '"put back"', () async {
      await leaveOutcomeUnknown(attempted: true);

      unawaited(controller().refresh());
      await _settle();
      adapter.requests.single.ok(value: false);
      await _settle();

      expect(state().useListeningHistory, isFalse);
      expect(state().isWriteOutcomeUnknown, isFalse);
      expect(state().hasWriteFailed, isTrue);
    });
  });

  group('marca de fallo y excepciones (M23a C5, M2 y B1)', () {
    test('M2: la relectura al reabrir no borra la marca de fallo', () async {
      await loaded(serverValue: true);
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      adapter.requests.single.unprocessable();
      await _settle();
      expect(state().hasWriteFailed, isTrue);

      unawaited(controller().refresh());
      await _settle();
      adapter.requests.last.ok(value: true);
      await _settle();

      expect(state().useListeningHistory, isTrue);
      expect(state().hasWriteFailed, isTrue);
    });

    test(
      'B1: una Error no deja las banderas atascadas gracias a los finally',
      () async {
        final _ThrowingRepository repository = _ThrowingRepository(
          StateError('inesperado'),
        );
        final ProviderContainer other = ProviderContainer(
          overrides: [
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            personalizationSettingsRepositoryProvider.overrideWithValue(
              repository,
            ),
          ],
        );
        addTearDown(other.dispose);
        other.read(personalizationSettingsControllerProvider);
        await _settle();
        final PersonalizationSettingsController notifier = other.read(
          personalizationSettingsControllerProvider.notifier,
        );

        await expectLater(
          notifier.set(useListeningHistory: false),
          throwsStateError,
          reason: 'un Error no se disfraza de respuesta inválida',
        );
        await notifier.set(useListeningHistory: false);
        await _settle();

        expect(repository.writes, 2, reason: 'la segunda pulsación sí sale');
      },
    );

    test(
      'B1: una excepción inesperada no deja el interruptor atascado',
      () async {
        final _ThrowingRepository repository = _ThrowingRepository(
          Exception('inesperado'),
        );
        final ProviderContainer other = ProviderContainer(
          overrides: [
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            personalizationSettingsRepositoryProvider.overrideWithValue(
              repository,
            ),
          ],
        );
        addTearDown(other.dispose);
        other.read(personalizationSettingsControllerProvider);
        await _settle();
        final PersonalizationSettingsController notifier = other.read(
          personalizationSettingsControllerProvider.notifier,
        );

        await notifier.set(useListeningHistory: false);
        await _settle();
        await notifier.set(useListeningHistory: false);
        await _settle();

        expect(repository.writes, 2, reason: 'la segunda pulsación sí sale');
        expect(
          other.read(personalizationSettingsControllerProvider).hasWriteFailed,
          isFalse,
        );
      },
    );
  });

  group('cambio de usuario', () {
    test('una respuesta de A no acaba en B', () async {
      await loaded(serverValue: true);
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      final _PendingRequest writeOfA = adapter.requests.single;
      adapter.requests.clear();

      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      await _settle();
      // B arranca con el valor por defecto y su propia lectura.
      expect(state().useListeningHistory, isNull);
      // El notifier se reconstruye al leerlo; su lectura sale después.
      await _settle();
      final _PendingRequest readOfB = adapter.requests.single;

      writeOfA.ok(value: false);
      await _settle();
      expect(state().useListeningHistory, isNull);

      readOfB.ok(value: true);
      await _settle();
      expect(state().useListeningHistory, isTrue);
    });

    test('el fallo de A tampoco deja aviso ni marca a B', () async {
      await loaded(serverValue: true);
      unawaited(controller().set(useListeningHistory: false));
      await _settle();
      final _PendingRequest writeOfA = adapter.requests.single;

      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      await _settle();
      writeOfA.unprocessable();
      await _settle();

      expect(state().hasWriteFailed, isFalse);
      expect(container.read(toastControllerProvider).message, isNull);
    });

    test('al cerrar sesión se limpia', () async {
      await loaded(serverValue: false);

      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs(null);
      await _settle();

      expect(state().useListeningHistory, isNull);
    });
  });
}
