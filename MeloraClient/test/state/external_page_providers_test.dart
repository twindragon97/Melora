// Proveedores de las páginas externas (M7 §3.1.1): piden al repositorio con
// el `browse_id` de la familia y la URL del servidor de la sesión.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _artistId = 'UCaaaaaaaaaaaaaaaaaaaaaa';

ProviderContainer _container(FakeExternalPageRepository repository) {
  return ProviderContainer(
    overrides: [
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(
          ({
            required String baseUrl,
            required String username,
            required String password,
            required bool rememberDevice,
            String? deviceName,
            String? platform,
            String? deviceId,
          }) async => LoginSuccess(buildLoginResponse()),
          bootstrapHandler: ({required String baseUrl}) async =>
              BootstrapSuccess(buildBootstrapResponse()),
        ),
      ),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      externalPageRepositoryProvider.overrideWithValue(repository),
    ],
  );
}

void main() {
  test('sin sesión no pregunta al repositorio y falla como network', () async {
    final FakeExternalPageRepository repository = FakeExternalPageRepository();
    final ProviderContainer container = _container(repository);
    addTearDown(container.dispose);

    final ExternalPageResult<ExternalArtistPage> result = await container.read(
      externalArtistPageProvider(_artistId).future,
    );

    expect(
      (result as ExternalPageFailure<ExternalArtistPage>).error,
      ExternalPageError.network,
    );
    expect(repository.artistCalls, isEmpty);
  });

  test('con sesión pide el browse_id de la familia', () async {
    final FakeExternalPageRepository repository = FakeExternalPageRepository(
      artistResult: const ExternalPageFailure<ExternalArtistPage>(
        ExternalPageError.notFound,
      ),
      albumResult: const ExternalPageFailure<ExternalAlbumPage>(
        ExternalPageError.notFound,
      ),
    );
    final ProviderContainer container = _container(repository);
    addTearDown(container.dispose);
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    await session.connect('https://music.melora.io');
    await session.signIn(
      username: 'joel',
      password: 'irrelevant',
      rememberDevice: true,
    );

    final ExternalPageResult<ExternalArtistPage> artist = await container.read(
      externalArtistPageProvider(_artistId).future,
    );
    final ExternalPageResult<ExternalAlbumPage> album = await container.read(
      externalAlbumPageProvider('MPREb_x').future,
    );

    expect(
      (artist as ExternalPageFailure<ExternalArtistPage>).error,
      ExternalPageError.notFound,
    );
    expect(album, isA<ExternalPageFailure<ExternalAlbumPage>>());
    expect(repository.artistCalls, <String>[_artistId]);
    expect(repository.albumCalls, <String>['MPREb_x']);
  });
}
