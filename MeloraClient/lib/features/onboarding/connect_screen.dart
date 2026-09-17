/// Pantalla "Connect to your server" (`m0-client-architecture.md` §9.1 #2,
/// bloque B6a). Campo de URL, mensaje de estado según `SessionController` y
/// un único botón de avance cuyo texto y acción dependen de la fase.
///
/// Seguridad de la conexión (`D-48`): si `detectSecurity` resuelve HTTP en
/// una dirección remota, `SessionController.connect` ya rechaza la conexión
/// y no hay forma de continuar de todos modos — esta pantalla solo muestra
/// el motivo. HTTP local se acepta, pero con un aviso visible.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/session.dart';
import '../../state/session_controller.dart';
import '../../state/ui_flags_controller.dart';
import '../../ui/ghost_button.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';

class ConnectScreen extends ConsumerStatefulWidget {
  const ConnectScreen({super.key});

  @override
  ConsumerState<ConnectScreen> createState() => _ConnectScreenState();
}

class _ConnectScreenState extends ConsumerState<ConnectScreen> {
  final TextEditingController _urlController = TextEditingController();

  @override
  void dispose() {
    _urlController.dispose();
    super.dispose();
  }

  /// Fase que se muestra: la real de `SessionController`, salvo que el panel
  /// `M0 demo states` la fuerce (única forma de ver `serverOk`, que no tiene
  /// URL de demo propia — ver la cabecera de `session_controller.dart`).
  ConnectionPhase _displayedPhase(ConnectionPhase realPhase) {
    return ref.watch(uiFlagsControllerProvider).forcedConnectionPhase ??
        realPhase;
  }

  /// El botón de avance se deshabilita mientras se comprueba la conexión, y
  /// exige una URL no vacía salvo cuando su acción ya no depende de
  /// escribirla (continuar hacia el login).
  bool _canSubmit(ConnectionPhase phase) {
    if (phase == ConnectionPhase.checking) {
      return false;
    }
    if (phase == ConnectionPhase.serverOk ||
        phase == ConnectionPhase.authRequired) {
      return true;
    }
    return _urlController.text.trim().isNotEmpty;
  }

  void _onPrimaryButtonPressed(ConnectionPhase phase) {
    switch (phase) {
      case ConnectionPhase.disconnected:
      case ConnectionPhase.incompatible:
      case ConnectionPhase.serverError:
        ref
            .read(sessionControllerProvider.notifier)
            .connect(_urlController.text.trim());
      case ConnectionPhase.serverOk:
        context.go(Routes.home);
      case ConnectionPhase.authRequired:
        context.go(Routes.login);
      case ConnectionPhase.checking:
      case ConnectionPhase.authenticated:
        break;
    }
  }

  String _buttonLabel(ConnectionPhase phase) {
    switch (phase) {
      case ConnectionPhase.disconnected:
        return AppStrings.connectConnectButton;
      case ConnectionPhase.checking:
        return AppStrings.connectConnectingButton;
      case ConnectionPhase.serverOk:
      case ConnectionPhase.authRequired:
      case ConnectionPhase.authenticated:
        return AppStrings.connectContinueButton;
      case ConnectionPhase.incompatible:
      case ConnectionPhase.serverError:
        return AppStrings.connectTryAgainButton;
    }
  }

  /// `null` en reposo sin ningún intento previo: no hay nada que anunciar
  /// todavía.
  ({String text, Color color})? _statusMessage(SessionState state, ConnectionPhase phase) {
    if (state.security == ConnectionSecurity.httpRemoteRejected) {
      return (
        text: state.errorMessage ?? AppStrings.connectNetworkError,
        color: AppColors.error,
      );
    }
    switch (phase) {
      case ConnectionPhase.disconnected:
        return null;
      case ConnectionPhase.checking:
        return (text: AppStrings.connectCheckingConnection, color: AppColors.textSecondary);
      case ConnectionPhase.serverOk:
        return (text: AppStrings.connectServerOk, color: AppColors.success);
      case ConnectionPhase.authRequired:
        return (text: AppStrings.connectAuthRequired, color: AppColors.textSecondary);
      case ConnectionPhase.incompatible:
        return (text: AppStrings.connectIncompatibleServer, color: AppColors.error);
      case ConnectionPhase.serverError:
        return (
          text: state.errorMessage ?? AppStrings.connectNetworkError,
          color: AppColors.error,
        );
      case ConnectionPhase.authenticated:
        return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final SessionState state = ref.watch(sessionControllerProvider);
    final ConnectionPhase phase = _displayedPhase(state.phase);
    final ({String text, Color color})? status = _statusMessage(state, phase);

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(AppSpacing.xl),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              const SizedBox(height: AppSpacing.xxl),
              Text(AppStrings.connectTitle, style: AppTypography.screenTitle(shell)),
              const SizedBox(height: AppSpacing.xl),
              MeloraTextField(
                label: AppStrings.connectServerUrlLabel,
                controller: _urlController,
                keyboardType: TextInputType.url,
                autofocus: true,
              ),
              if (status != null) ...<Widget>[
                const SizedBox(height: AppSpacing.md),
                Text(
                  status.text,
                  style: AppTypography.body.copyWith(color: status.color),
                ),
              ],
              if (state.security == ConnectionSecurity.httpLocalUnencrypted) ...<Widget>[
                const SizedBox(height: AppSpacing.md),
                const _InsecureConnectionWarning(),
              ],
              const SizedBox(height: AppSpacing.xxl),
              ValueListenableBuilder<TextEditingValue>(
                valueListenable: _urlController,
                builder: (BuildContext context, TextEditingValue value, _) {
                  final bool canSubmit = _canSubmit(phase);
                  return PrimaryButton(
                    label: _buttonLabel(phase),
                    onPressed: canSubmit
                        ? () => _onPrimaryButtonPressed(phase)
                        : null,
                    shell: shell,
                  );
                },
              ),
              const SizedBox(height: AppSpacing.md),
              GhostButton(
                label: AppStrings.connectScanQrCode,
                onPressed: null,
                disabledReason: AppStrings.connectScanQrCodeDisabledHint,
                shell: shell,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _InsecureConnectionWarning extends StatelessWidget {
  const _InsecureConnectionWarning();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(AppSpacing.md),
      decoration: BoxDecoration(
        color: AppColors.warning.withValues(alpha: AppColors.chipBackgroundOpacity),
        borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          const Icon(Icons.lock_open, color: AppColors.warning, size: AppSpacing.stateIconSize),
          const SizedBox(width: AppSpacing.sm),
          Expanded(
            child: Text(
              AppStrings.connectInsecureLocalNetworkWarning,
              style: AppTypography.body.copyWith(color: AppColors.warning),
            ),
          ),
        ],
      ),
    );
  }
}
