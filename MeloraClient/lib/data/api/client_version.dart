/// Versión de cliente e identificación `X-Melora-Client`
/// (`docs/decisions/0011-api-contract-and-versioning.md` §1,
/// `docs/decisions/0016-meloraclient-networking.md` punto 6).
///
/// `kMeloraClientVersion` **debe** coincidir con la parte SemVer de
/// `version:` en `pubspec.yaml` (sin el `+build`). No se lee `pubspec.yaml`
/// en tiempo de ejecución para evitar una dependencia nueva
/// (`package_info_plus`) solo para esto; en su lugar,
/// `test/architecture/client_version_matches_pubspec_test.dart` compara
/// ambos valores y falla si alguien cambia uno sin el otro.
library;

/// SemVer del cliente. Es lo que viaja en `X-Melora-Client` y lo que el
/// servidor compara contra `minimum_client_version` en el handshake.
const String kMeloraClientVersion = '0.1.0';

/// Compone `X-Melora-Client: melora-flutter/<semver> (<plataforma>)`. La
/// plataforma la pasa quien conoce la plataforma real
/// (`LayoutResolver.platformName`, único sitio que consulta la plataforma en
/// toda la app); esta función no decide ni consulta nada por su cuenta.
String buildClientHeaderValue({required String platformName}) {
  return 'melora-flutter/$kMeloraClientVersion ($platformName)';
}
