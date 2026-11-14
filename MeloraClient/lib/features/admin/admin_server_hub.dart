/// Hub «Server» de escritorio (M24b C7, marcos D02a/D02b): tres filas, Storage,
/// Providers y Server settings, cada una con su subtítulo de estado y su propia
/// página con la miga «Server ›».
///
/// Una fila cuyo subtítulo no se pudo cargar sigue siendo pulsable («—»). Cada
/// fila se ve con su permiso; el hub entero, con `server.status.read` o
/// `server.settings.read` (lo decide la barra lateral y `AdminScreen`).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/user.dart';
import '../../state/session_controller.dart';
import '../../ui/hoverable.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/profile_screen.dart' show duplicatesEntrySubtitle;
import '../profile/sub_page.dart';
import 'server_admin_entries.dart';

class AdminServerHub extends ConsumerWidget {
  const AdminServerHub({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Set<Permission> permissions = ref
        .watch(sessionControllerProvider)
        .permissions;

    return SubPage(
      title: AppStrings.adminServerTitle,
      lead: AppStrings.adminServerLead,
      isAdmin: true,
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.desktop,
          rows: <SettingsRow>[
            for (final ServerAdminEntry entry in visibleServerAdminEntries(
              permissions,
            ))
              SettingsRow.label(
                label: entry.title,
                subtitle: entry.subtitle(ref),
                warning: entry.warning?.call(ref),
                showChevron: true,
                onTap: () => context.go(Routes.adminSection(entry.section)),
              ),
            // Aparte de `serverAdminEntries`: esa lista también la leen el
            // perfil móvil y Ajustes, que no llevan esta fila (maqueta D01).
            if (permissions.contains(Permission.catalogCorrect))
              SettingsRow.label(
                label: AppStrings.duplicatesTitle,
                subtitle: duplicatesEntrySubtitle(ref),
                showChevron: true,
                onTap: () => context.go(Routes.adminSection('duplicates')),
              ),
          ],
        ),
      ],
    );
  }
}

/// `.crumb` de la maqueta: «Server ›», 12 px en negrita. Vuelve al hub.
class ServerBreadcrumb extends StatelessWidget {
  const ServerBreadcrumb({super.key});

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      child: Hoverable(
        onTap: () => context.go(Routes.adminSection('server')),
        builder: (bool hovered) => Text(
          AppStrings.adminServerBreadcrumb,
          style: AppTypography.chip.copyWith(
            fontSize: 12,
            fontWeight: FontWeight.w700,
            color: hovered ? AppColors.textSecondary : AppColors.textFaint,
          ),
        ),
      ),
    );
  }
}
