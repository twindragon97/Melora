/// Planificador del plazo de las capas optimistas (Pause all, rotar).
///
/// Es distinto de `toastSchedulerProvider` a propósito: las pruebas anulan el de
/// los avisos para silenciarlos, y si el plazo colgara de ése quedaría anulado
/// sin querer y ninguna prueba lo ejercitaría.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'toast_controller.dart';

final Provider<ToastScheduler> optimismSchedulerProvider =
    Provider<ToastScheduler>((Ref ref) => realToastScheduler);
