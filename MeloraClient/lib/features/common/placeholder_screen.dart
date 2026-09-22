import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../ui/strings/app_strings.dart';

/// ANDAMIO DEL BLOQUE B5.
///
/// Pantalla mínima para una ruta del inventario de `m0-client-architecture.md`
/// §9 que todavía no tiene UI propia: muestra su nombre, deja claro que es
/// un placeholder y, si se le dan [links], permite seguir navegando para
/// poder probar la navegación de extremo a extremo. Los bloques siguientes
/// sustituyen cada uso de este widget por la pantalla real.
class PlaceholderScreen extends ConsumerWidget {
  const PlaceholderScreen({
    required this.title,
    this.links = const [],
    super.key,
  });

  final String title;
  final List<PlaceholderLink> links;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);

    return Scaffold(
      backgroundColor: AppColors.app,
      appBar: AppBar(backgroundColor: AppColors.app, title: Text(title)),
      body: ListView(
        padding: const EdgeInsets.all(AppSpacing.lg),
        children: <Widget>[
          Text(title, style: AppTypography.screenTitle(shell)),
          const SizedBox(height: AppSpacing.sm),
          const Text(
            AppStrings.scaffoldPlaceholderNotice,
            style: AppTypography.caption,
          ),
          if (links.isNotEmpty) ...<Widget>[
            const SizedBox(height: AppSpacing.xl),
            for (final PlaceholderLink link in links)
              Padding(
                padding: const EdgeInsets.only(bottom: AppSpacing.sm),
                child: OutlinedButton(
                  onPressed: () => context.push(link.path),
                  child: Text(link.label),
                ),
              ),
          ],
        ],
      ),
    );
  }
}

/// Un enlace de navegación de prueba dentro de una [PlaceholderScreen].
class PlaceholderLink {
  const PlaceholderLink(this.label, this.path);

  final String label;
  final String path;
}
