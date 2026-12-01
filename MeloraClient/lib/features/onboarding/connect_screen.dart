/// "Connect to your server", copiada del prototipo (M:L58-92).
///
/// Anatomía: logo, título y explicación; etiqueta y caja de la URL; banner de
/// estado; botón de avance cuyo texto cambia con la fase; separador "or" y
/// "Scan QR code".
///
/// Diferencias deliberadas con el prototipo, todas por decisión aprobada:
/// - Los chips "Try a connection state" del prototipo **no se implementan**:
///   eran un atajo de la maqueta (§9.4). Las fases se fuerzan desde Ajustes →
///   M0 demo states.
/// - "Scan QR code" está **visible pero deshabilitado**, con su motivo (§9.3):
///   el QR solo contendrá la URL del servidor, nunca credenciales (`D-27`).
/// - Seguridad de la conexión (`D-48`): HTTP hacia una dirección remota se
///   rechaza y no hay forma de continuar; HTTP en red local se admite, con un
///   aviso visible. El rechazo lo decide `SessionController.connect`; esta
///   pantalla solo lo enseña.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/session.dart';
import '../../data/auth/token_store.dart';
import '../../state/session_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/ghost_button.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/field_box.dart';
import 'onboarding_widgets.dart';

class ConnectScreen extends ConsumerStatefulWidget {
  const ConnectScreen({super.key});

  @override
  ConsumerState<ConnectScreen> createState() => _ConnectScreenState();
}

class _ConnectScreenState extends ConsumerState<ConnectScreen> {
  /// El prototipo enseña la dirección ya escrita (M:L68). M2 lo dejó vacío
  /// porque no había ninguna dirección real que recordar; desde M5 (D-97) sí
  /// la hay: la del último servidor al que te conectaste.
  final TextEditingController _urlController = TextEditingController();

  @override
  void initState() {
    super.initState();
    // D-97: la dirección del servidor **no es un secreto**, y olvidarla no
    // protegía nada mientras obligaba a reescribirla en cada arranque. Lo
    // notó el owner probando M4: entrar sin marcar "Remember this device" y
    // volver a abrir la app no le pedía la contraseña, le pedía la
    // dirección.
    //
    // Se rellena solo si el campo sigue vacío: si el usuario ya empezó a
    // escribir, pisarle lo escrito sería peor que no recordar nada.
    Future<void>.microtask(() async {
      final String? remembered = await ref
          .read(tokenStoreProvider)
          .readLastServerUrl();
      if (!mounted || remembered == null || remembered.isEmpty) {
        return;
      }
      if (_urlController.text.isEmpty) {
        setState(() => _urlController.text = remembered);
      }
    });
  }

  @override
  void dispose() {
    _urlController.dispose();
    super.dispose();
  }

  /// Mientras dura la reanudación pedida con "Try again": el almacén puede
  /// tardar hasta 30 s en rendirse y el control tiene que decirlo.
  bool _isRetrying = false;

  bool _canSubmit(SessionState state) {
    final ConnectionPhase phase = state.phase;
    if (_isRetrying || phase == ConnectionPhase.checking) {
      return false;
    }
    if (phase == ConnectionPhase.serverOk ||
        phase == ConnectionPhase.authRequired) {
      return true;
    }
    return _urlController.text.trim().isNotEmpty;
  }

  /// Repite la reanudación del arranque y va donde habría ido el splash. Si el
  /// almacén sigue sin contestar, la marca de estado se queda y el aviso también.
  Future<void> _retryResume() async {
    if (_isRetrying) {
      return;
    }
    setState(() => _isRetrying = true);
    try {
      await ref.read(sessionControllerProvider.notifier).resume();
    } finally {
      if (mounted) {
        setState(() => _isRetrying = false);
      }
    }
    if (!mounted) {
      return;
    }
    switch (ref.read(sessionControllerProvider).phase) {
      case ConnectionPhase.authenticated:
        context.go(Routes.home);
      case ConnectionPhase.authRequired:
      case ConnectionPhase.serverOk:
        context.go(Routes.login);
      case ConnectionPhase.disconnected:
      case ConnectionPhase.checking:
      case ConnectionPhase.serverError:
      case ConnectionPhase.incompatible:
        break;
    }
  }

  void _onPrimaryPressed(SessionState state) {
    switch (state.phase) {
      case ConnectionPhase.disconnected:
      case ConnectionPhase.incompatible:
      case ConnectionPhase.serverError:
        ref
            .read(sessionControllerProvider.notifier)
            .connect(_urlController.text.trim());
      case ConnectionPhase.serverOk:
      case ConnectionPhase.authRequired:
        context.go(Routes.login);
      case ConnectionPhase.checking:
      case ConnectionPhase.authenticated:
        break;
    }
  }

  String _buttonLabel(ConnectionPhase phase) => switch (phase) {
    ConnectionPhase.disconnected => AppStrings.connectConnectButton,
    ConnectionPhase.checking => AppStrings.connectConnectingButton,
    ConnectionPhase.serverOk ||
    ConnectionPhase.authRequired ||
    ConnectionPhase.authenticated => AppStrings.connectContinueButton,
    ConnectionPhase.incompatible ||
    ConnectionPhase.serverError => AppStrings.connectTryAgainButton,
  };

  /// Banner de estado, con los colores del prototipo (M:L1152). `null` en
  /// reposo: todavía no hay nada que decir.
  StatusBanner? _banner(SessionState state, ConnectionPhase phase) {
    if (state.security == ConnectionSecurity.httpRemoteRejected) {
      return StatusBanner(
        color: AppColors.error,
        title: AppStrings.connectRemoteHttpRejected,
        message: AppStrings.connectRemoteHttpRejectedSub,
      );
    }
    if (state.storedSessionUnreadable) {
      return StatusBanner(
        color: AppColors.warning,
        title: AppStrings.connectStoredSessionUnreadable,
        message: AppStrings.connectStoredSessionUnreadableSub,
      );
    }
    return switch (phase) {
      ConnectionPhase.disconnected || ConnectionPhase.authenticated => null,
      ConnectionPhase.checking => StatusBanner(
        color: AppColors.blueLight,
        title: AppStrings.connectCheckingConnection,
        message: AppStrings.connectCheckingConnectionSub,
      ),
      ConnectionPhase.serverOk => StatusBanner(
        color: AppColors.success,
        title: AppStrings.connectServerOk,
        message: AppStrings.connectServerOkSub,
      ),
      ConnectionPhase.authRequired => StatusBanner(
        color: AppColors.violetLight,
        title: AppStrings.connectAuthRequired,
        message: AppStrings.connectAuthRequiredSub,
      ),
      ConnectionPhase.incompatible => StatusBanner(
        color: AppColors.warning,
        title: AppStrings.connectIncompatibleServer,
        message: AppStrings.connectIncompatibleServerSub,
      ),
      ConnectionPhase.serverError => StatusBanner(
        color: AppColors.error,
        title: AppStrings.connectNetworkError,
        message: AppStrings.connectNetworkErrorSub,
      ),
    };
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final SessionState state = ref.watch(sessionControllerProvider);
    final ConnectionPhase phase = state.phase;
    final StatusBanner? banner = _banner(state, phase);
    final bool fieldHasError =
        phase == ConnectionPhase.serverError ||
        phase == ConnectionPhase.incompatible ||
        state.security == ConnectionSecurity.httpRemoteRejected;

    return Scaffold(
      backgroundColor: AppColors.app,
      body: OnboardingBackground(
        glow: const Color(0x332E7BFF),
        child: SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(26, 62, 26, 40),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Align(
                  alignment: Alignment.centerLeft,
                  child: Image.asset(meloraLogoAsset, width: 52, height: 52),
                ),
                const SizedBox(height: 26),
                Text(
                  AppStrings.connectTitle,
                  style: AppTypography.display,
                ),
                const SizedBox(height: 11),
                ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 300),
                  child: Text(
                    AppStrings.connectSubtitle,
                    style: AppTypography.lead,
                  ),
                ),
                const SizedBox(height: 26),
                const FieldLabel(AppStrings.connectServerUrlLabel),
                const SizedBox(height: 9),
                FieldBox(
                  controller: _urlController,
                  hint: AppStrings.connectServerUrlHint,
                  keyboardType: TextInputType.url,
                  hasError: fieldHasError,
                  onChanged: (_) => setState(() {}),
                ),
                if (banner != null) ...<Widget>[
                  const SizedBox(height: 9),
                  banner,
                ],
                if (state.security ==
                    ConnectionSecurity.httpLocalUnencrypted) ...<Widget>[
                  const SizedBox(height: 9),
                  StatusBanner(
                    color: AppColors.warning,
                    title: AppStrings.connectInsecureLocalNetworkWarning,
                    message: AppStrings.connectInsecureLocalNetworkWarningSub,
                  ),
                ],
                if (state.forgetFailed) ...<Widget>[
                  const SizedBox(height: 9),
                  StatusBanner(
                    color: AppColors.warning,
                    icon: Icons.info_outline_rounded,
                    title: AppStrings.accountSavedSignInNotRemoved,
                    announce: true,
                  ),
                ],
                const SizedBox(height: 26),
                PrimaryButton(
                  label: _buttonLabel(phase),
                  size: ButtonSize.large,
                  shell: shell,
                  onPressed: _canSubmit(state)
                      ? () => _onPrimaryPressed(state)
                      : null,
                ),
                // Acción secundaria: con el almacén colgado el formulario
                // sigue conectando; reintentar la sesión guardada es opcional.
                if (state.storedSessionUnreadable) ...<Widget>[
                  const SizedBox(height: 12),
                  GhostButton(
                    label: AppStrings.connectTryAgainButton,
                    size: ButtonSize.large,
                    shell: shell,
                    isLoading: _isRetrying,
                    onPressed: _retryResume,
                  ),
                ],
                const SizedBox(height: 26),
                const _OrDivider(),
                const SizedBox(height: 26),
                GhostButton(
                  label: AppStrings.connectScanQrCode,
                  size: ButtonSize.large,
                  shell: shell,
                  onPressed: null,
                  disabledReason: AppStrings.connectScanQrCodeDisabledHint,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Separador "— or —" (M:L81).
class _OrDivider extends StatelessWidget {
  const _OrDivider();

  @override
  Widget build(BuildContext context) {
    final Widget line = Expanded(
      child: Divider(height: 1, thickness: 1, color: AppColors.veil(0x17)),
    );
    return Row(
      children: <Widget>[
        line,
        const SizedBox(width: 14),
        Text(
          AppStrings.connectOr.toUpperCase(),
          style: AppTypography.fieldLabel.copyWith(
            letterSpacing: 1.2,
            fontWeight: FontWeight.w600,
            color: AppColors.textDisabled,
          ),
        ),
        const SizedBox(width: 14),
        line,
      ],
    );
  }
}
