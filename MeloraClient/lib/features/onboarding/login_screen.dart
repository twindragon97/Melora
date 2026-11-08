/// Inicio de sesión, copiado del prototipo (M:L94-127).
///
/// Anatomía: chip verde con el servidor y "Online"; "Welcome back" y su
/// explicación; usuario y contraseña con "Show"; casilla "Remember this
/// device"; botón "Sign in"; y al pie, el servidor con el enlace "Change".
///
/// `D-26`: "Remember this device" solo decide si el refresh token puede
/// guardarse en el almacenamiento seguro del dispositivo. En el prototipo es
/// una **casilla**, no un interruptor.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/login_result.dart';
import '../../domain/session.dart';
import '../../state/session_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/field_box.dart';
import 'onboarding_widgets.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen> {
  final TextEditingController _usernameController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final FocusNode _passwordFocusNode = FocusNode();

  bool _obscurePassword = true;

  /// El prototipo arranca con la casilla marcada (M:L1039, `remember: true`).
  bool _rememberDevice = true;
  bool _isSubmitting = false;
  String? _validationError;
  ConnectionPhase _lastKnownPhase = ConnectionPhase.authRequired;

  @override
  void dispose() {
    _usernameController.dispose();
    _passwordController.dispose();
    _passwordFocusNode.dispose();
    super.dispose();
  }

  Future<void> _onSignInPressed() async {
    // Mientras `_isSubmitting` sea `true` el botón ignora nuevas pulsaciones
    // (`docs/specifications/m3-login.md` §6.2): sin este freno, un doble
    // toque consumiría dos de los cinco intentos por minuto por IP.
    if (_isSubmitting) {
      return;
    }

    final String username = _usernameController.text.trim();
    final String password = _passwordController.text;

    setState(() {
      _validationError = username.isEmpty
          ? AppStrings.loginUsernameRequired
          : password.isEmpty
          ? AppStrings.loginPasswordRequired
          : null;
    });
    if (_validationError != null) {
      return;
    }

    setState(() => _isSubmitting = true);
    final LoginResult result = await ref
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: username,
          password: password,
          rememberDevice: _rememberDevice,
        );
    if (!mounted) {
      return;
    }
    // B3 (revisión M3): decide por el tipo cerrado de `LoginResult`, no
    // comparando `errorMessage` contra el texto de interfaz de
    // `AppStrings.loginInvalidCredentials` -- ese texto se puede traducir o
    // coincidir con otro sin que ninguna prueba de tipos lo detecte.
    if (result is LoginInvalidCredentials) {
      // Credenciales incorrectas (`docs/specifications/m3-login.md` §6.2): el
      // campo de contraseña se vacía y conserva el foco, el de usuario se
      // mantiene. Rate limited y servidor inalcanzable dejan el mismo tipo de
      // estado (`authRequired` + `errorMessage`) pero no vacían nada escrito.
      _passwordController.clear();
      FocusScope.of(context).requestFocus(_passwordFocusNode);
    }
    setState(() => _isSubmitting = false);
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final SessionState state = ref.watch(sessionControllerProvider);

    if (_lastKnownPhase != ConnectionPhase.authenticated &&
        state.phase == ConnectionPhase.authenticated) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          context.go(Routes.home);
        }
      });
    }
    _lastKnownPhase = state.phase;

    final String serverHost = _hostOf(state.server?.url);
    final String? error = _validationError ?? state.errorMessage;

    return Scaffold(
      backgroundColor: AppColors.app,
      body: OnboardingBackground(
        glow: const Color(0x24FF2D87),
        child: SafeArea(
          child: LayoutBuilder(
            builder: (BuildContext context, BoxConstraints constraints) {
              return SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(26, 62, 26, 40),
                child: ConstrainedBox(
                  constraints: BoxConstraints(
                    minHeight: constraints.maxHeight - 102,
                  ),
                  child: IntrinsicHeight(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: <Widget>[
                        Align(
                          alignment: Alignment.centerLeft,
                          child: _OnlineChip(host: serverHost),
                        ),
                        const SizedBox(height: 24),
                        const Text(
                          AppStrings.loginTitle,
                          style: AppTypography.display,
                        ),
                        const SizedBox(height: 10),
                        Text(
                          AppStrings.loginSubtitle,
                          style: AppTypography.lead.copyWith(height: 1.5),
                        ),
                        const SizedBox(height: 24),
                        const FieldLabel(AppStrings.loginUsernameLabel),
                        const SizedBox(height: 8),
                        FieldBox(
                          controller: _usernameController,
                          autofocus: true,
                          hasError: error != null,
                        ),
                        const SizedBox(height: 14),
                        const FieldLabel(AppStrings.loginPasswordLabel),
                        const SizedBox(height: 8),
                        FieldBox(
                          controller: _passwordController,
                          focusNode: _passwordFocusNode,
                          obscureText: _obscurePassword,
                          hasError: error != null,
                          onSubmitted: (_) => _onSignInPressed(),
                          trailing: GestureDetector(
                            onTap: () => setState(
                              () => _obscurePassword = !_obscurePassword,
                            ),
                            child: Text(
                              _obscurePassword
                                  ? AppStrings.loginShowPassword
                                  : AppStrings.loginHidePassword,
                              style: AppTypography.listValue,
                            ),
                          ),
                        ),
                        if (error != null) ...<Widget>[
                          const SizedBox(height: 12),
                          Text(
                            error,
                            style: AppTypography.caption.copyWith(
                              color: AppColors.errorLight,
                            ),
                          ),
                        ],
                        if (state.noticeMessage != null) ...<Widget>[
                          const SizedBox(height: 12),
                          StatusBanner(
                            color: AppColors.success,
                            icon: Icons.check_circle_outline_rounded,
                            title: state.noticeMessage!,
                            announce: true,
                          ),
                        ],
                        if (state.forgetFailed) ...<Widget>[
                          const SizedBox(height: 12),
                          const StatusBanner(
                            color: AppColors.warning,
                            icon: Icons.info_outline_rounded,
                            title: AppStrings.accountSavedSignInNotRemoved,
                            announce: true,
                          ),
                        ],
                        const SizedBox(height: 14),
                        _RememberCheckbox(
                          value: _rememberDevice,
                          onChanged: () => setState(
                            () => _rememberDevice = !_rememberDevice,
                          ),
                        ),
                        const SizedBox(height: 24),
                        PrimaryButton(
                          label: AppStrings.loginSubmit,
                          size: ButtonSize.large,
                          shell: shell,
                          isLoading: _isSubmitting,
                          onPressed: _onSignInPressed,
                        ),
                        const SizedBox(height: 8),
                        // Sin marco propio: texto secundario bajo «Sign in»
                        // (M24a §4.5.3).
                        Align(
                          alignment: Alignment.center,
                          child: TextButton(
                            onPressed: _isSubmitting
                                ? null
                                : () => context.go(Routes.acceptInvite),
                            child: Text(
                              AppStrings.acceptInviteEntry,
                              style: AppTypography.listValue.copyWith(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                        ),
                        // Desviación: los marcos no dibujan esta entrada
                        // (M24a-4 C2); mismo tratamiento que «Accept invite».
                        Align(
                          alignment: Alignment.center,
                          child: TextButton(
                            onPressed: _isSubmitting
                                ? null
                                : () => context.go(Routes.resetPassword),
                            child: Text(
                              AppStrings.resetPasswordEntry,
                              style: AppTypography.listValue.copyWith(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                        ),
                        const Spacer(),
                        const SizedBox(height: 24),
                        Text(
                          AppStrings.loginServerLabel,
                          style: AppTypography.caption.copyWith(
                            fontWeight: FontWeight.w600,
                            color: AppColors.textFaint,
                          ),
                        ),
                        const SizedBox(height: 6),
                        Align(
                          alignment: Alignment.centerLeft,
                          child: GestureDetector(
                            onTap: () async {
                              // CF-8 F2: con un envío en curso no se cambia de
                              // servidor; el login pendiente sería de otro.
                              if (_isSubmitting) {
                                return;
                              }
                              // Se espera antes de navegar: `changeServer`
                              // pasó a ser asíncrono al olvidar también la
                              // dirección recordada (D-97), y navegar antes
                              // llevaría a la pantalla de conexión con el
                              // estado del servidor anterior todavía puesto.
                              await ref
                                  .read(sessionControllerProvider.notifier)
                                  .changeServer();
                              if (context.mounted) {
                                context.go(Routes.connect);
                              }
                            },
                            child: Text(
                              '$serverHost · ${AppStrings.loginChangeServer}',
                              style: AppTypography.listValue.copyWith(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              );
            },
          ),
        ),
      ),
    );
  }

  /// Host legible del servidor conectado: `music.melora.io` en vez de la URL
  /// completa, como lo enseña el prototipo.
  String _hostOf(String? url) {
    if (url == null || url.isEmpty) {
      return '';
    }
    return Uri.tryParse(url)?.host.isNotEmpty == true
        ? Uri.parse(url).host
        : url;
  }
}

/// Chip verde "music.melora.io · Online" (M:L96-99).
class _OnlineChip extends StatelessWidget {
  const _OnlineChip({required this.host});

  final String host;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
      decoration: BoxDecoration(
        color: AppColors.success.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 7,
            height: 7,
            decoration: const BoxDecoration(
              color: AppColors.success,
              shape: BoxShape.circle,
              boxShadow: <BoxShadow>[
                BoxShadow(color: AppColors.success, blurRadius: 10),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Text(
            '$host · ${AppStrings.loginOnline}',
            style: AppTypography.chip.copyWith(color: AppColors.success),
          ),
        ],
      ),
    );
  }
}

/// Casilla "Remember this device" (M:L117-120): cuadrado de 22 px y radio 7,
/// relleno con degradado y con ✓ cuando está marcada.
class _RememberCheckbox extends StatelessWidget {
  const _RememberCheckbox({required this.value, required this.onChanged});

  final bool value;
  final VoidCallback onChanged;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      checked: value,
      label: AppStrings.loginRememberDevice,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onChanged,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Row(
            children: <Widget>[
              Container(
                width: 22,
                height: 22,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  gradient: value ? AppGradients.playSmall : null,
                  borderRadius: BorderRadius.circular(7),
                  border: value
                      ? null
                      : Border.all(color: const Color(0x33FFFFFF)),
                ),
                child: value
                    ? const Icon(
                        Icons.check_rounded,
                        size: 15,
                        color: AppColors.textPrimary,
                      )
                    : null,
              ),
              const SizedBox(width: 11),
              Text(
                AppStrings.loginRememberDevice,
                style: AppTypography.listTitle.copyWith(
                  fontSize: 14,
                  fontWeight: FontWeight.w500,
                  color: AppColors.textSecondary,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
