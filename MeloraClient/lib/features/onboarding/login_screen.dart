/// Pantalla de inicio de sesión (`m0-client-architecture.md` §9.1 #3,
/// bloque B6a). Chip con el servidor conectado, usuario, contraseña con
/// mostrar/ocultar, interruptor "Remember this device" y botón Sign in.
///
/// `SessionController.signIn` es síncrono (mock, sin red real): el estado de
/// carga es local a esta pantalla, con un retardo simulado
/// (`AppSpacing.loginSubmitSimulatedDelay`) solo para que sea visible.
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
import '../../ui/melora_text_field.dart';
import '../../ui/melora_toggle.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen> {
  final TextEditingController _usernameController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();

  bool _obscurePassword = true;
  bool _rememberDevice = false;
  bool _isSubmitting = false;
  String? _usernameError;
  String? _passwordError;
  ConnectionPhase _lastKnownPhase = ConnectionPhase.authRequired;

  @override
  void dispose() {
    _usernameController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  void _onSignInPressed() {
    final String username = _usernameController.text.trim();
    final String password = _passwordController.text;

    setState(() {
      _usernameError = username.isEmpty
          ? AppStrings.loginUsernameRequired
          : null;
      _passwordError = password.isEmpty
          ? AppStrings.loginPasswordRequired
          : null;
    });

    if (_usernameError != null || _passwordError != null) {
      return;
    }

    setState(() => _isSubmitting = true);
    Future<void>.delayed(AppSpacing.loginSubmitSimulatedDelay, () {
      if (!mounted) {
        return;
      }
      ref
          .read(sessionControllerProvider.notifier)
          .signIn(
            username: username,
            password: password,
            rememberDevice: _rememberDevice,
          );
      setState(() => _isSubmitting = false);
    });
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

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(AppSpacing.xl),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              const SizedBox(height: AppSpacing.xxl),
              Text(
                AppStrings.loginTitle,
                style: AppTypography.screenTitle(shell),
              ),
              const SizedBox(height: AppSpacing.lg),
              _ConnectedServerChip(server: state.server),
              const SizedBox(height: AppSpacing.xl),
              MeloraTextField(
                label: AppStrings.loginUsernameLabel,
                controller: _usernameController,
                errorText: _usernameError,
                keyboardType: TextInputType.text,
                autofocus: true,
              ),
              const SizedBox(height: AppSpacing.md),
              MeloraTextField(
                label: AppStrings.loginPasswordLabel,
                controller: _passwordController,
                obscureText: _obscurePassword,
                errorText: _passwordError,
                suffix: TextButton(
                  onPressed: () =>
                      setState(() => _obscurePassword = !_obscurePassword),
                  child: Text(
                    _obscurePassword
                        ? AppStrings.loginShowPassword
                        : AppStrings.loginHidePassword,
                    style: AppTypography.caption.copyWith(
                      color: AppColors.blueLight,
                    ),
                  ),
                ),
              ),
              if (state.errorMessage != null) ...<Widget>[
                const SizedBox(height: AppSpacing.md),
                Text(
                  state.errorMessage!,
                  style: AppTypography.body.copyWith(color: AppColors.error),
                ),
              ],
              const SizedBox(height: AppSpacing.lg),
              Row(
                children: <Widget>[
                  const Expanded(
                    child: Text(
                      AppStrings.loginRememberDevice,
                      style: AppTypography.body,
                    ),
                  ),
                  MeloraToggle(
                    value: _rememberDevice,
                    onChanged: (bool value) =>
                        setState(() => _rememberDevice = value),
                  ),
                ],
              ),
              const SizedBox(height: AppSpacing.xxl),
              PrimaryButton(
                label: AppStrings.loginSubmit,
                isLoading: _isSubmitting,
                onPressed: _isSubmitting ? null : _onSignInPressed,
                shell: shell,
              ),
              const SizedBox(height: AppSpacing.lg),
              Center(
                child: TextButton(
                  onPressed: () {
                    ref.read(sessionControllerProvider.notifier).changeServer();
                    context.go(Routes.connect);
                  },
                  child: Text(
                    AppStrings.loginChangeServer,
                    style: AppTypography.body.copyWith(
                      color: AppColors.blueLight,
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ConnectedServerChip extends StatelessWidget {
  const _ConnectedServerChip({required this.server});

  final ServerInfo? server;

  @override
  Widget build(BuildContext context) {
    final String label =
        '${AppStrings.loginConnectedToLabel}: '
        '${server?.serverName ?? server?.url ?? ''}';

    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.md,
        vertical: AppSpacing.sm,
      ),
      decoration: BoxDecoration(
        color: AppColors.surfaceRaised,
        borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          const Icon(Icons.dns, color: AppColors.textMuted, size: AppSpacing.stateDotSize * 3),
          const SizedBox(width: AppSpacing.sm),
          Text(label, style: AppTypography.caption),
        ],
      ),
    );
  }
}
