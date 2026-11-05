// Doble de `LastFmRepository` para las pruebas del controlador de Last.fm
// (M21 C2). Cada llamada se resuelve con un manejador que la prueba sustituye;
// por defecto el servidor dice «no vinculado».

import 'dart:async';

import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/domain/lastfm.dart';

const LastFmStatus lastFmNotLinkedStatus = LastFmStatus(
  linkState: LastFmLinkState.notLinked,
  readiness: PersonalizationReadiness.insufficient,
);

LastFmStatus lastFmPendingStatus({
  String url = 'https://www.last.fm/api/auth/?api_key=k&token=t',
  DateTime? expiresAt,
}) => LastFmStatus(
  linkState: LastFmLinkState.pending,
  readiness: PersonalizationReadiness.insufficient,
  pending: LastFmPending(
    authorizeUrl: url,
    expiresAt: expiresAt ?? DateTime.now().add(const Duration(hours: 1)),
    callbackAvailable: true,
  ),
);

const LastFmStatus lastFmLinkedStatus = LastFmStatus(
  linkState: LastFmLinkState.linked,
  username: 'joel',
  readiness: PersonalizationReadiness.insufficient,
);

const LastFmStatus lastFmAuthErrorStatus = LastFmStatus(
  linkState: LastFmLinkState.authError,
  username: 'joel',
  readiness: PersonalizationReadiness.insufficient,
);

class FakeLastFmRepository implements LastFmRepository {
  Future<LastFmResult<LastFmStatus>> Function() onStatus = () async =>
      const LastFmSuccess<LastFmStatus>(lastFmNotLinkedStatus);
  Future<LastFmResult<LastFmStatus>> Function() onStartLink = () =>
      Completer<Never>().future;
  Future<LastFmResult<LastFmStatus>> Function() onConfirm = () =>
      Completer<Never>().future;
  Future<LastFmResult<void>> Function() onCancelPending = () async =>
      const LastFmSuccess<void>(null);
  Future<LastFmResult<void>> Function() onUnlink = () async =>
      const LastFmSuccess<void>(null);

  Future<LastFmResult<LastFmStatus>> Function() onRetryScrobbles = () =>
      Completer<Never>().future;

  Future<LastFmResult<LastFmStatus>> Function() onSyncLovedNow = () =>
      Completer<Never>().future;

  Future<LastFmResult<List<RecentScrobbleResponse>>> Function() onRecent =
      () async => const LastFmSuccess<List<RecentScrobbleResponse>>(
        <RecentScrobbleResponse>[],
      );

  /// Llamadas en orden: `status`, `startLink`, `confirmLink`, `cancelPending`,
  /// `unlink`, `retryScrobbles`, `recentScrobbles`.
  final List<String> calls = <String>[];

  @override
  Future<LastFmResult<LastFmStatus>> status({required String baseUrl}) {
    calls.add('status');
    return onStatus();
  }

  @override
  Future<LastFmResult<LastFmStatus>> startLink({required String baseUrl}) {
    calls.add('startLink');
    return onStartLink();
  }

  @override
  Future<LastFmResult<LastFmStatus>> confirmLink({required String baseUrl}) {
    calls.add('confirmLink');
    return onConfirm();
  }

  @override
  Future<LastFmResult<void>> cancelPending({required String baseUrl}) {
    calls.add('cancelPending');
    return onCancelPending();
  }

  @override
  Future<LastFmResult<LastFmStatus>> retryScrobbles({required String baseUrl}) {
    calls.add('retryScrobbles');
    return onRetryScrobbles();
  }

  @override
  Future<LastFmResult<LastFmStatus>> syncLovedNow({required String baseUrl}) {
    calls.add('syncLovedNow');
    return onSyncLovedNow();
  }

  @override
  Future<LastFmResult<List<RecentScrobbleResponse>>> recentScrobbles({
    required String baseUrl,
  }) {
    calls.add('recentScrobbles');
    return onRecent();
  }

  @override
  Future<LastFmResult<void>> unlink({required String baseUrl}) {
    calls.add('unlink');
    return onUnlink();
  }
}
