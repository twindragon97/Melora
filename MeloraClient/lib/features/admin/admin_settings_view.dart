/// Pantalla «Server settings» de administración (M24b C5, marcos 06/D06) y el
/// cambio de la retención del registro de auditoría (07/D07).
///
/// Tres filas independientes: nombre (solo lectura), retención y diario de
/// seguridad. Cada lectura tiene su provider y su fallo persistente, así que
/// una que falla no tapa a las otras (06c). Sin `server.settings.manage` la
/// retención es solo lectura; sin `server.status.read` la fila del diario se
/// oculta.
///
/// El cambio de retención pide reautenticación con el componente de M24a
/// (`runWithRecentReauth`) y conserva el valor tecleado ante cualquier fallo.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/server_settings_repository.dart';
import '../../domain/session.dart';
import '../../domain/user.dart';
import '../../state/server_settings_providers.dart';
import '../../state/session_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/strings/app_strings.dart';
import '../onboarding/onboarding_widgets.dart' show StatusBanner;
import '../profile/profile_screen.dart' show serverHost;
import '../profile/sub_page.dart';
import 'admin_server_hub.dart' show ServerBreadcrumb;
import '../reauth/reauth_sheet.dart';

/// Cuánto dura el resaltado de la fila tras guardar.
const Duration _highlightDuration = Duration(milliseconds: 1800);

/// Lado mínimo del área pulsable de «Change» y «Try again».
const double _tapSize = 48;

bool _reduceMotion(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

class AdminSettingsView extends ConsumerStatefulWidget {
  const AdminSettingsView({super.key});

  @override
  ConsumerState<AdminSettingsView> createState() => _AdminSettingsViewState();
}

class _AdminSettingsViewState extends ConsumerState<AdminSettingsView> {
  /// El valor recién guardado: se enseña sin releer, para no pasar por una
  /// espera entre «Saving…» y el resultado.
  int? _savedDays;
  bool _isHighlighted = false;
  Timer? _highlightTimer;

  @override
  void dispose() {
    _highlightTimer?.cancel();
    super.dispose();
  }

  Future<void> _change(int currentDays) async {
    final int? days = await showMeloraSheet<int>(
      context: context,
      title: AppStrings.settingsRetention,
      subtitle: AppStrings.retentionSheetHint,
      cancelOnMobile: true,
      children: <Widget>[_RetentionEditor(initialDays: currentDays)],
    );
    if (days == null || !mounted) {
      return;
    }
    setState(() {
      _savedDays = days;
      _isHighlighted = true;
    });
    _highlightTimer?.cancel();
    _highlightTimer = Timer(_highlightDuration, () {
      if (mounted) {
        setState(() => _isHighlighted = false);
      }
    });
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        AppStrings.retentionChanged(days),
        Directionality.of(context),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final ServerInfo? server = session.server;
    final String name = server == null
        ? ''
        : (server.serverName.isNotEmpty
              ? server.serverName
              : serverHost(server.url));
    final bool canManage = session.permissions.contains(
      Permission.serverSettingsManage,
    );
    final bool canReadStatus = session.permissions.contains(
      Permission.serverStatusRead,
    );
    final AsyncValue<int?> retention = ref.watch(auditRetentionProvider);
    final bool isDesktop = ref.watch(meloraShellProvider) == MeloraShell.desktop;

    return SubPage(
      title: AppStrings.settingsTitle,
      isAdmin: true,
      desktopBreadcrumb: const ServerBreadcrumb(),
      children: <Widget>[
        _Group(
          label: AppStrings.settingsServerGroup,
          rows: <Widget>[
            _Row(
              label: AppStrings.settingsServerName,
              subtitle: const _Help(AppStrings.settingsServerNameHelp),
              trailing: Text(
                name,
                style: _valueStyle.copyWith(color: AppColors.textSecondary),
              ),
            ),
          ],
        ),
        _Group(
          label: AppStrings.settingsSecurityGroup,
          rows: <Widget>[
            _retentionRow(retention, canManage, isDesktop),
            if (canReadStatus) _JournalRow(isDesktop: isDesktop),
          ],
        ),
      ],
    );
  }

  /// Móvil (06a): el valor es el subtítulo y «Change» una píldora. Escritorio
  /// (D06a): texto de ayuda, valor a la derecha y la píldora.
  Widget _retentionRow(
    AsyncValue<int?> retention,
    bool canManage,
    bool isDesktop,
  ) {
    if (retention.isLoading && _savedDays == null) {
      return _Row(
        label: AppStrings.settingsRetention,
        subtitle: isDesktop
            ? const _Help(AppStrings.settingsRetentionHelp)
            : const _Help(AppStrings.storageMeasuring),
        trailing: isDesktop
            ? const Text(AppStrings.storageMeasuring, style: _mutedStyle)
            : null,
      );
    }
    final int? days = _savedDays ?? retention.value;
    if (days == null) {
      return _Row(
        label: AppStrings.settingsRetention,
        subtitle: const _FailedHint(AppStrings.settingsRetentionFailed),
        trailing: _Pill(
          label: AppStrings.settingsTryAgain,
          isBlue: true,
          onTap: () => ref.invalidate(auditRetentionProvider),
        ),
      );
    }
    final String valueText = AppStrings.settingsDays(days);
    return _Row(
      label: AppStrings.settingsRetention,
      isHighlighted: _isHighlighted,
      subtitle: isDesktop
          ? const _Help(AppStrings.settingsRetentionHelp)
          : _Help(
              valueText,
              color: _isHighlighted ? AppColors.blueLight : null,
            ),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          if (isDesktop) ...<Widget>[
            Text(valueText, style: _valueStyle),
            const SizedBox(width: 14),
          ],
          if (canManage)
            _Pill(
              label: AppStrings.settingsChange,
              onTap: () => _change(days),
            ),
        ],
      ),
    );
  }
}

const TextStyle _valueStyle = TextStyle(
  fontSize: 13.5,
  fontWeight: FontWeight.w600,
  color: AppColors.textPrimary,
);
const TextStyle _mutedStyle = TextStyle(
  fontSize: 13,
  color: AppColors.textMuted,
);

class _Group extends StatelessWidget {
  const _Group({required this.label, required this.rows});

  final String label;
  final List<Widget> rows;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Semantics(
          header: true,
          child: Text(
            label.toUpperCase(),
            style: AppTypography.fieldLabel.copyWith(
              fontSize: 10.5,
              letterSpacing: 1.2,
              color: AppColors.textMuted,
            ),
          ),
        ),
        const SizedBox(height: 8),
        Container(
          width: double.infinity,
          decoration: BoxDecoration(
            color: AppColors.surface,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: AppColors.cardBorder),
          ),
          clipBehavior: Clip.antiAlias,
          child: Column(children: rows),
        ),
      ],
    );
  }
}

class _Row extends StatelessWidget {
  const _Row({
    required this.label,
    this.subtitle,
    this.trailing,
    this.isHighlighted = false,
  });

  final String label;
  final Widget? subtitle;
  final Widget? trailing;
  final bool isHighlighted;

  @override
  Widget build(BuildContext context) {
    return AnimatedContainer(
      duration: _reduceMotion(context)
          ? Duration.zero
          : const Duration(milliseconds: 300),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      color: isHighlighted
          ? AppColors.tint(AppColors.blueLight, 0.14)
          : Colors.transparent,
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  label,
                  style: AppTypography.cardTitle.copyWith(fontSize: 14),
                ),
                if (subtitle != null) ...<Widget>[
                  const SizedBox(height: 2),
                  subtitle!,
                ],
              ],
            ),
          ),
          if (trailing != null) ...<Widget>[
            const SizedBox(width: 12),
            trailing!,
          ],
        ],
      ),
    );
  }
}

/// Línea de apoyo bajo la etiqueta de una fila.
class _Help extends StatelessWidget {
  const _Help(this.text, {this.color});

  final String text;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return Text(
      text,
      style: AppTypography.caption.copyWith(
        color: color ?? AppColors.textMuted,
      ),
    );
  }
}

/// `.pill` de las maquetas. El área pulsable mide al menos 48 px; la píldora
/// visible es más pequeña.
class _Pill extends StatelessWidget {
  const _Pill({required this.label, required this.onTap, this.isBlue = false});

  final String label;
  final VoidCallback onTap;

  /// «Try again» va en azul (06c); «Change», neutra.
  final bool isBlue;

  @override
  Widget build(BuildContext context) {
    final Color color = isBlue ? AppColors.blueLight : AppColors.textPrimary;
    return Semantics(
      button: true,
      label: label,
      excludeSemantics: true,
      onTap: onTap,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: ConstrainedBox(
          key: ValueKey<String>('settings-pill-$label'),
          constraints: const BoxConstraints(
            minWidth: _tapSize,
            minHeight: _tapSize,
          ),
          child: Center(
            widthFactor: 1,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
              decoration: BoxDecoration(
                color: AppColors.tint(color, isBlue ? 0.16 : 0.1),
                borderRadius: BorderRadius.circular(99),
              ),
              child: Text(
                label,
                style: AppTypography.chip.copyWith(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: color,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Fallo persistente de una lectura: icono y texto, nunca solo color.
class _FailedHint extends StatelessWidget {
  const _FailedHint(this.message);

  final String message;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        const Icon(
          Icons.warning_amber_rounded,
          size: 14,
          color: AppColors.warningLight,
        ),
        const SizedBox(width: 5),
        Flexible(child: _Help(message)),
      ],
    );
  }
}

class _JournalRow extends ConsumerWidget {
  const _JournalRow({required this.isDesktop});

  final bool isDesktop;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<SecurityJournalStatus?> journal = ref.watch(
      securityJournalProvider,
    );
    if (journal.isLoading) {
      return _Row(
        label: AppStrings.settingsJournal,
        subtitle: _Help(
          isDesktop
              ? AppStrings.settingsJournalHelp
              : AppStrings.storageMeasuring,
        ),
        trailing: isDesktop
            ? const Text(AppStrings.storageMeasuring, style: _mutedStyle)
            : null,
      );
    }
    final SecurityJournalStatus? status = journal.value;
    if (status == null) {
      return _Row(
        label: AppStrings.settingsJournal,
        subtitle: const _FailedHint(AppStrings.settingsJournalFailed),
        trailing: _Pill(
          label: AppStrings.settingsTryAgain,
          isBlue: true,
          onTap: () => ref.invalidate(securityJournalProvider),
        ),
      );
    }
    final _JournalDisplay shown = _JournalDisplay.of(status);
    // Móvil (06a-c): el estado es el subtítulo. Escritorio (D06a-c): ayuda o
    // detalle como subtítulo y el estado como chip a la derecha.
    return _Row(
      label: AppStrings.settingsJournal,
      subtitle: isDesktop
          ? _Help(shown.desktopSubtitle)
          : _StatusText(shown: shown, text: shown.detail),
      trailing: isDesktop
          ? _StatusChip(shown: shown, text: shown.chipText)
          : null,
    );
  }
}

/// Qué enseñar del diario según su estado, con icono y color además del texto.
class _JournalDisplay {
  const _JournalDisplay({
    required this.icon,
    required this.color,
    required this.chipText,
    required this.detail,
    required this.desktopSubtitle,
  });

  final IconData icon;
  final Color color;

  /// Etiqueta corta del chip de escritorio.
  final String chipText;

  /// Texto completo del subtítulo móvil.
  final String detail;
  final String desktopSubtitle;

  factory _JournalDisplay.of(SecurityJournalStatus status) {
    if (!status.isWritable) {
      return const _JournalDisplay(
        icon: Icons.error_outline_rounded,
        color: AppColors.error,
        chipText: AppStrings.settingsJournalNotWritable,
        detail: AppStrings.settingsJournalNotWritable,
        desktopSubtitle: AppStrings.settingsJournalNotWritableHelp,
      );
    }
    if (status.hasAlarm) {
      final String attention = AppStrings.settingsJournalAttention(
        status.pendingLines,
        status.oldestPendingAgeSeconds == null
            ? null
            : AppStrings.settingsAge(status.oldestPendingAgeSeconds!),
      );
      return _JournalDisplay(
        icon: Icons.warning_amber_rounded,
        color: AppColors.warningLight,
        chipText: AppStrings.settingsJournalNeedsAttentionChip,
        detail: attention,
        desktopSubtitle: attention,
      );
    }
    return const _JournalDisplay(
      icon: Icons.check_rounded,
      color: AppColors.success,
      chipText: AppStrings.settingsJournalHealthy,
      detail: AppStrings.settingsJournalHealthy,
      desktopSubtitle: AppStrings.settingsJournalHelp,
    );
  }
}

class _StatusText extends StatelessWidget {
  const _StatusText({required this.shown, required this.text});

  final _JournalDisplay shown;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Icon(shown.icon, size: 14, color: shown.color),
        const SizedBox(width: 5),
        Flexible(child: _Help(text, color: shown.color)),
      ],
    );
  }
}

class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.shown, required this.text});

  final _JournalDisplay shown;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.tint(shown.color, 0.16),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Icon(shown.icon, size: 14, color: shown.color),
          const SizedBox(width: 5),
          Text(
            text,
            style: AppTypography.chip.copyWith(
              fontSize: 11.5,
              fontWeight: FontWeight.w700,
              color: shown.color,
            ),
          ),
        ],
      ),
    );
  }
}

/// Cuerpo de la hoja (móvil) o el diálogo (escritorio) de 07/D07. Se cierra con
/// los días nuevos cuando el servidor los acepta; con cualquier fallo se queda
/// abierta y conserva lo tecleado.
class _RetentionEditor extends ConsumerStatefulWidget {
  const _RetentionEditor({required this.initialDays});

  final int initialDays;

  @override
  ConsumerState<_RetentionEditor> createState() => _RetentionEditorState();
}

class _RetentionEditorState extends ConsumerState<_RetentionEditor> {
  late final TextEditingController _days = TextEditingController(
    text: '${widget.initialDays}',
  );
  String? _fieldError;
  String? _banner;
  bool _isSaving = false;

  @override
  void dispose() {
    _days.dispose();
    super.dispose();
  }

  void _announce(String message) {
    unawaited(
      SemanticsService.sendAnnouncement(
        View.of(context),
        message,
        Directionality.of(context),
      ),
    );
  }

  Future<void> _save() async {
    if (_isSaving) {
      return;
    }
    final int? days = int.tryParse(_days.text.trim());
    if (days == null || days <= 0) {
      setState(() => _fieldError = AppStrings.retentionEmpty);
      _announce(AppStrings.retentionEmpty);
      return;
    }
    if (days > retentionMaximumDays) {
      setState(() => _fieldError = AppStrings.retentionAboveMaximum);
      _announce(AppStrings.retentionAboveMaximum);
      return;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    setState(() {
      _isSaving = true;
      _fieldError = null;
      _banner = null;
    });
    final ServerSettingsRepository repository = ref.read(
      serverSettingsRepositoryProvider,
    );
    final NavigatorState navigator = Navigator.of(context, rootNavigator: true);
    final RetentionChangeResult? result =
        await runWithRecentReauth<RetentionChangeResult>(
          context,
          () => repository.changeAuditRetention(baseUrl: baseUrl, days: days),
          needsReauth: (RetentionChangeResult r) =>
              r is RetentionReauthRequired,
        );
    if (!mounted) {
      return;
    }
    switch (result) {
      case null:
        // Canceló la contraseña: no se cambió nada y el valor sigue aquí.
        setState(() => _isSaving = false);
      case RetentionChanged(days: final int saved):
        // Quien vigile la lectura (la fila del perfil, bajo esta pantalla) debe
        // ver el valor nuevo; la fila de aquí sigue con `_savedDays`.
        // Quien vigile la lectura (la fila del perfil, bajo esta pantalla) debe
        // ver el valor nuevo; la fila de aquí sigue con `_savedDays`.
        ref.invalidate(auditRetentionProvider);
        navigator.pop(saved);
      case RetentionBelowMinimum():
        _showFieldError(AppStrings.retentionBelowMinimum);
      case RetentionAboveMaximum():
        _showFieldError(AppStrings.retentionAboveMaximum);
      case RetentionInvalidDays():
        _showFieldError(AppStrings.retentionInvalid);
      case RetentionPermissionDenied():
        _showBanner(AppStrings.retentionPermissionDenied);
      case RetentionChangeFailure(reachedServer: final bool reachedServer):
        _showBanner(
          reachedServer
              ? AppStrings.retentionServerError
              : AppStrings.retentionNetworkError,
        );
      case RetentionChangeUnconfirmed():
        // El servidor respondió 2xx: probablemente guardó. La fila relee el
        // valor real en vez de quedarse con el viejo.
        ref.invalidate(auditRetentionProvider);
        _showBanner(AppStrings.retentionUnconfirmed);
      case RetentionReauthRequired():
        // `runWithRecentReauth` ya reintentó; si sigue pidiéndola, no cambió.
        _showBanner(AppStrings.retentionServerError);
    }
  }

  void _showFieldError(String message) {
    setState(() {
      _isSaving = false;
      _fieldError = message;
    });
    _announce(message);
  }

  void _showBanner(String message) {
    setState(() {
      _isSaving = false;
      _banner = message;
    });
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final String label = _isSaving
        ? AppStrings.retentionSaving
        : (_banner == null
              ? AppStrings.retentionSave
              : AppStrings.retentionRetry);
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          // Móvil (07a): sin etiqueta y con «days» dentro del campo. Escritorio
          // (D07a): etiqueta «Days».
          // Sin etiqueta visible, el lector de pantalla sigue oyendo «Days».
          MeloraTextField(
            semanticLabel: AppStrings.retentionField,
            label: shell == MeloraShell.desktop
                ? AppStrings.retentionField
                : '',
            suffix: shell == MeloraShell.desktop
                ? null
                : const Padding(
                    padding: EdgeInsets.only(right: AppSpacing.lg),
                    child: Center(
                      widthFactor: 1,
                      child: Text(
                        AppStrings.retentionDaysSuffix,
                        style: _mutedStyle,
                      ),
                    ),
                  ),
            enabled: !_isSaving,
            controller: _days,
            autofocus: true,
            keyboardType: TextInputType.number,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => _save(),
            errorText: _fieldError == null ? null : '✕ $_fieldError',
            onChanged: (_) => setState(() => _fieldError = null),
          ),
          if (_banner != null) ...<Widget>[
            const SizedBox(height: 14),
            StatusBanner(
              color: AppColors.error,
              icon: Icons.error_outline,
              title: _banner!,
              announce: true,
            ),
          ],
          const SizedBox(height: 14),
          Semantics(
            button: true,
            enabled: !_isSaving,
            excludeSemantics: true,
            label: label,
            onTap: _isSaving ? null : _save,
            child: GestureDetector(
              onTap: _isSaving ? null : _save,
              child: Container(
                height: 48,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  gradient: AppGradients.primary(shell),
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    if (_isSaving && !_reduceMotion(context)) ...<Widget>[
                      const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: AppColors.textPrimary,
                        ),
                      ),
                      const SizedBox(width: 10),
                    ],
                    Text(
                      label,
                      style: AppTypography.button.copyWith(
                        color: AppColors.textPrimary,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(height: 10),
        ],
      ),
    );
  }
}
