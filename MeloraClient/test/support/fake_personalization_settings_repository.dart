// Doble del repositorio de ajustes de personalización (M23a C2): responde al
// instante con el valor que se le dé, sin red. Los `testWidgets` que abren
// Privacy lo usan para no dejar a Dio con temporizadores pendientes.

import 'package:melora_client/data/api/personalization_settings_repository.dart';

class FakePersonalizationSettingsRepository
    implements PersonalizationSettingsRepository {
  bool storedValue = true;

  @override
  Future<PersonalizationSettingsResult> read({required String baseUrl}) async =>
      PersonalizationSettingsSuccess(useListeningHistory: storedValue);

  @override
  Future<PersonalizationSettingsResult> write({
    required String baseUrl,
    required bool useListeningHistory,
  }) async {
    storedValue = useListeningHistory;
    return PersonalizationSettingsSuccess(useListeningHistory: storedValue);
  }
}
