/// Las tres entradas de administración del servidor (Storage, Providers y
/// Server settings) y el permiso de cada una, en una sola definición (M24b
/// R2c, spec `m24b-instance.md` §1). Las pintan la tarjeta de administración
/// del perfil móvil, `_AdminGroup` de Ajustes de escritorio y el hub de
/// escritorio; `AdminScreen` aplica el mismo permiso a la ruta.
///
/// El orden es el de la maqueta (D02a): Storage, Providers, Server settings.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/admin_providers_repository.dart';
import '../../domain/user.dart';
import '../../state/admin_providers_provider.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/profile_screen.dart'
    show
        serverSettingsEntrySubtitle,
        serverSettingsNeedsAttention,
        storageEntrySubtitle;

class ServerAdminEntry {
  const ServerAdminEntry({
    required this.section,
    required this.title,
    required this.icon,
    required this.permission,
    required this.subtitle,
    this.warning,
  });

  /// Segmento de la ruta `/admin/<section>`.
  final String section;
  final String title;
  final IconData icon;
  final Permission permission;
  final String Function(WidgetRef ref) subtitle;

  /// Aviso ámbar que acompaña al subtítulo (02b), o `null`.
  final String? Function(WidgetRef ref)? warning;
}

/// «All working», «⚠ {n} need attention» o «—» mientras no hay lista (§3.4).
String providersEntrySubtitle(WidgetRef ref) {
  final AdminProvidersResult? result = ref
      .watch(adminProvidersProvider)
      .value;
  if (result is! AdminProvidersApplied) {
    return AppStrings.providersUnknown;
  }
  final int attention = providersNeedingAttention(result.providers);
  return attention == 0
      ? AppStrings.providersAllWorking
      : AppStrings.providersNeedAttention(attention);
}

String? serverSettingsEntryWarning(WidgetRef ref) =>
    serverSettingsNeedsAttention(ref) ? AppStrings.settingsEntryAttention : null;

/// Getter y no `final`: los títulos dependen del idioma y una lista global
/// fijaría el del primer acceso.
List<ServerAdminEntry> get serverAdminEntries => <ServerAdminEntry>[
  ServerAdminEntry(
    section: 'storage',
    title: AppStrings.adminStorageTitle,
    icon: Icons.storage_rounded,
    permission: Permission.serverStatusRead,
    subtitle: storageEntrySubtitle,
  ),
  ServerAdminEntry(
    section: 'providers',
    title: AppStrings.adminProvidersTitle,
    icon: Icons.swap_horiz_rounded,
    permission: Permission.serverStatusRead,
    subtitle: providersEntrySubtitle,
  ),
  const ServerAdminEntry(
    section: 'settings',
    title: AppStrings.settingsTitle,
    icon: Icons.tune_rounded,
    permission: Permission.serverSettingsRead,
    subtitle: serverSettingsEntrySubtitle,
    warning: serverSettingsEntryWarning,
  ),
];

/// Las entradas que [permissions] deja ver, en orden.
List<ServerAdminEntry> visibleServerAdminEntries(Set<Permission> permissions) =>
    <ServerAdminEntry>[
      for (final ServerAdminEntry entry in serverAdminEntries)
        if (permissions.contains(entry.permission)) entry,
    ];

/// El permiso de una sección de servidor; `null` si [section] no es de ellas.
/// El hub (`server`) se abre con cualquiera de los dos permisos.
bool? serverSectionAllowed(String section, Set<Permission> permissions) {
  if (section == 'server') {
    return permissions.contains(Permission.serverStatusRead) ||
        permissions.contains(Permission.serverSettingsRead);
  }
  for (final ServerAdminEntry entry in serverAdminEntries) {
    if (entry.section == section) {
      return permissions.contains(entry.permission);
    }
  }
  return null;
}
