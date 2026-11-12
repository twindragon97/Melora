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

/// Altura mínima del área pulsable de «Change» y «Try again».
const double _tapHeight = 44;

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
              help: AppStrings.settingsServerNameHelp,
              value: Text(name, style: _valueStyle),
            ),
          ],
        ),
        _Group(
          label: AppStrings.settingsSecurityGroup,
          rows: <Widget>[
            _retentionRow(retention, canManage),
            if (canReadStatus) const _JournalRow(),
          ],
        ),
      ],
    );
  }

  Widget _retentionRow(AsyncValue<int?> retention, bool canManage) {
    if (retention.isLoading && _savedDays == null) {
      return const _Row(
        label: AppStrings.settingsRetention,
        value: Text(AppStrings.storageMeasuring, style: _mutedStyle),
      );
    }
    final int? days = _savedDays ?? retention.value;
    if (days == null) {
      return _Row(
        label: AppStrings.settingsRetention,
        value: _FailedValue(
          message: AppStrings.settingsRetentionFailed,
          onRetry: () => ref.invalidate(auditRetentionProvider),
        ),
      );
    }
    return _Row(
      label: AppStrings.settingsRetention,
      isHighlighted: _isHighlighted,
      // Wrap y no Row: en 412 px el valor y «Change» no caben a la vez junto a
      // la etiqueta, y «Change» pasa a la línea de abajo en vez de salirse.
      value: Wrap(
        alignment: WrapAlignment.end,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 14,
        children: <Widget>[
          Text(AppStrings.settingsDays(days), style: _valueStyle),
          if (canManage)
            _LinkButton(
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
    required this.value,
    this.help,
    this.isHighlighted = false,
  });

  final String label;
  final String? help;
  final Widget value;
  final bool isHighlighted;

  @override
  Widget build(BuildContext context) {
    return AnimatedContainer(
      duration: _reduceMotion(context)
          ? Duration.zero
          : const Duration(milliseconds: 300),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      color: isHighlighted ? const Color(0x333B82F6) : Colors.transparent,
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
                if (help != null)
                  Text(
                    help!,
                    style: AppTypography.caption.copyWith(
                      color: AppColors.textMuted,
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 12),
          Flexible(child: value),
        ],
      ),
    );
  }
}

class _LinkButton extends StatelessWidget {
  const _LinkButton({required this.label, required this.onTap});

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: label,
      excludeSemantics: true,
      onTap: onTap,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: _tapHeight),
          child: Center(
            widthFactor: 1,
            child: Text(
              label,
              style: AppTypography.chip.copyWith(
                fontSize: 13,
                fontWeight: FontWeight.w700,
                color: AppColors.blueLight,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Fallo persistente de una lectura, con su reintento propio.
class _FailedValue extends StatelessWidget {
  const _FailedValue({required this.message, required this.onRetry});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Wrap(
      alignment: WrapAlignment.end,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: 12,
      children: <Widget>[
        Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            const Icon(
              Icons.warning_amber_rounded,
              size: 16,
              color: AppColors.warningLight,
            ),
            const SizedBox(width: 6),
            Flexible(child: Text(message, style: _mutedStyle)),
          ],
        ),
        _LinkButton(label: AppStrings.settingsTryAgain, onTap: onRetry),
      ],
    );
  }
}

class _JournalRow extends ConsumerWidget {
  const _JournalRow();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<SecurityJournalStatus?> journal = ref.watch(
      securityJournalProvider,
    );
    final Widget value;
    if (journal.isLoading) {
      value = const Text(AppStrings.storageMeasuring, style: _mutedStyle);
    } else if (journal.value == null) {
      value = _FailedValue(
        message: AppStrings.settingsJournalFailed,
        onRetry: () => ref.invalidate(securityJournalProvider),
      );
    } else {
      value = _JournalValue(status: journal.value!);
    }
    return _Row(label: AppStrings.settingsJournal, value: value);
  }
}

class _JournalValue extends StatelessWidget {
  const _JournalValue({required this.status});

  final SecurityJournalStatus status;

  @override
  Widget build(BuildContext context) {
    final (IconData, Color, String) shown = !status.isWritable
        ? (
            Icons.error_outline_rounded,
            AppColors.error,
            AppStrings.settingsJournalNotWritable,
          )
        : status.hasAlarm
        ? (
            Icons.warning_amber_rounded,
            AppColors.warningLight,
            AppStrings.settingsJournalAttention(
              status.pendingLines,
              status.oldestPendingAgeSeconds == null
                  ? null
                  : AppStrings.settingsAge(status.oldestPendingAgeSeconds!),
            ),
          )
        : (
            Icons.check_rounded,
            AppColors.success,
            AppStrings.settingsJournalHealthy,
          );
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Icon(shown.$1, size: 16, color: shown.$2),
        const SizedBox(width: 6),
        Flexible(
          child: Text(shown.$3, style: _valueStyle.copyWith(color: shown.$2)),
        ),
      ],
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
          MeloraTextField(
            label: AppStrings.retentionField,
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
