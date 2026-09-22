/// Widget raíz de Melora: una única app Flutter, con el `ThemeData` y el
/// router que correspondan al shell resuelto por [LayoutResolver].
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import 'layout_resolver.dart';
import 'routing/desktop_router.dart';
import 'routing/mobile_router.dart';
import 'theme/melora_shell.dart';
import 'theme/melora_theme.dart';

/// Construye el `GoRouter` una sola vez por shell. Depende únicamente de
/// [meloraShellProvider], así que no se reconstruye (y no se pierde el
/// estado de navegación) mientras la plataforma resuelta no cambie, algo
/// que en producción nunca ocurre en caliente.
final Provider<GoRouter> _routerProvider = Provider<GoRouter>((Ref ref) {
  final MeloraShell shell = ref.watch(meloraShellProvider);
  return shell == MeloraShell.mobile
      ? buildMobileRouter()
      : buildDesktopRouter();
});

class MeloraApp extends ConsumerWidget {
  const MeloraApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final GoRouter router = ref.watch(_routerProvider);

    return MaterialApp.router(
      debugShowCheckedModeBanner: false,
      theme: shell == MeloraShell.mobile
          ? MeloraTheme.mobile()
          : MeloraTheme.desktop(),
      routerConfig: router,
    );
  }
}
