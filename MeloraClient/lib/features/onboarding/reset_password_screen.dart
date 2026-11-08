/// Canjear un reset de credencial sin sesión (M24a-4 C2).
///
/// Un solo paso: código o enlace, contraseña nueva y su confirmación. Los
/// marcos no dibujan esta pantalla (desviación): se compone con los mismos
/// componentes que «Accept invite». Escritorio es el mismo flujo dentro de
/// `DesktopOnboardingFrame`. Al terminar vuelve al login con un aviso; el reset
/// no crea sesión.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/password_reset_repository.dart';
import '../../data/api/reset_code.dart';
import '../../domain/password_policy.dart';
import '../../state/session_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/field_box.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import 'onboarding_widgets.dart';

class ResetPasswordScreen extends ConsumerStatefulWidget {
  const ResetPasswordScreen({super.key});

  @override
  ConsumerState<ResetPasswordScreen> createState() =>
      _ResetPasswordScreenState();
}

class _ResetPasswordScreenState extends ConsumerState<ResetPasswordScreen> {
  final TextEditingController _codeController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final TextEditingController _confirmController = TextEditingController();

  bool _isSubmitting = false;
  String? _codeError;
  String? _passwordError;
  String? _confirmError;

  /// Fallo del servidor o de la red: persistente, junto al botón.
  String? _bannerText;

  /// La espera por `429` no es un error del código: no marca ningún campo y
  /// sigue aunque se cambie el código.
  bool _isWaiting = false;
  Timer? _waitTimer;

  @override
  void dispose() {
    _waitTimer?.cancel();
    _codeController.dispose();
    _passwordController.dispose();
    _confirmController.dispose();
    super.dispose();
  }

  Future<void> _onSubmit() async {
    if (_isSubmitting || _isWaiting) {
      return;
    }
    final String? code = normalizeResetCode(_codeController.text);
    // La contraseña va tal cual, sin recortar: el servidor tampoco recorta.
    final String password = _passwordController.text;
    final String? codeError = code == null
        ? AppStrings.resetPasswordCodeRequired
        : null;
    final String? passwordError = isPasswordLengthValid(password)
        ? null
        : AppStrings.changePasswordPolicy;
    final String? confirmError = password == _confirmController.text
        ? null
        : AppStrings.acceptInvitePasswordsDoNotMatch;
    if (code == null || passwordError != null || confirmError != null) {
      setState(() {
        _codeError = codeError;
        _passwordError = passwordError;
        _confirmError = confirmError;
        _bannerText = null;
      });
      return;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      setState(() => _bannerText = AppStrings.resetPasswordFailed);
      return;
    }
    setState(() {
      _isSubmitting = true;
      _codeError = null;
      _passwordError = null;
      _confirmError = null;
      _bannerText = null;
    });
    final PasswordResetResult result = await ref
        .read(passwordResetRepositoryProvider)
        .redeem(baseUrl: baseUrl, code: code, newPassword: password);
    if (!mounted) {
      return;
    }
    if (result is PasswordResetSuccess) {
      ref
          .read(sessionControllerProvider.notifier)
          .showLoginNotice(AppStrings.resetPasswordDone);
      context.go(Routes.login);
      return;
    }
    setState(() {
      _isSubmitting = false;
      switch (result) {
        case PasswordResetSuccess():
          break;
        case PasswordResetInvalid():
          _bannerText = AppStrings.resetPasswordInvalid;
        case PasswordResetRateLimited(:final Duration retryAfter):
          _startWaiting(retryAfter);
        case PasswordResetUnavailable():
          _bannerText = AppStrings.resetPasswordUnavailable;
        case PasswordResetFailure():
          _bannerText = AppStrings.resetPasswordFailed;
      }
    });
  }

  void _startWaiting(Duration retryAfter) {
    final int seconds = retryAfter.inSeconds < 1 ? 1 : retryAfter.inSeconds;
    _bannerText = AppStrings.resetPasswordRateLimited(seconds);
    _isWaiting = true;
    _waitTimer?.cancel();
    _waitTimer = Timer(retryAfter, () {
      if (mounted) {
        setState(() {
          _isWaiting = false;
          _bannerText = null;
        });
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    return Scaffold(
      backgroundColor: AppColors.app,
      body: OnboardingBackground(
        glow: AppColors.pink.withValues(alpha: 0.14),
        child: SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(26, 62, 26, 40),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                const Text(
                  AppStrings.resetPasswordTitle,
                  style: AppTypography.display,
                ),
                const SizedBox(height: 10),
                Text(
                  AppStrings.resetPasswordLead,
                  style: AppTypography.lead.copyWith(height: 1.5),
                ),
                const SizedBox(height: 24),
                const FieldLabel(AppStrings.resetPasswordCodeLabel),
                const SizedBox(height: 8),
                FieldBox(
                  controller: _codeController,
                  autofocus: true,
                  autocorrect: false,
                  enableSuggestions: false,
                  hasError: _codeError != null,
                  onChanged: (_) => setState(() => _codeError = null),
                ),
                if (_codeError != null) ...<Widget>[
                  const SizedBox(height: 7),
                  _InlineMessage(_codeError!),
                ],
                const SizedBox(height: 14),
                const FieldLabel(AppStrings.resetPasswordNewLabel),
                const SizedBox(height: 7),
                FieldBox(
                  controller: _passwordController,
                  obscureText: true,
                  hasError: _passwordError != null,
                  onChanged: (_) => setState(() => _passwordError = null),
                ),
                if (_passwordError != null) ...<Widget>[
                  const SizedBox(height: 7),
                  _InlineMessage(_passwordError!),
                ],
                const SizedBox(height: 14),
                const FieldLabel(AppStrings.resetPasswordConfirmLabel),
                const SizedBox(height: 7),
                FieldBox(
                  controller: _confirmController,
                  obscureText: true,
                  hasError: _confirmError != null,
                  onChanged: (_) => setState(() => _confirmError = null),
                  onSubmitted: (_) => _onSubmit(),
                ),
                if (_confirmError != null) ...<Widget>[
                  const SizedBox(height: 7),
                  _InlineMessage(_confirmError!),
                ],
                if (_bannerText != null) ...<Widget>[
                  const SizedBox(height: 14),
                  _InlineMessage(_bannerText!, isWaiting: _isWaiting),
                ],
                const SizedBox(height: 22),
                PrimaryButton(
                  label: _isSubmitting
                      ? AppStrings.resetPasswordSubmitting
                      : AppStrings.resetPasswordSubmit,
                  size: ButtonSize.large,
                  shell: shell,
                  isLoading: _isSubmitting,
                  onPressed: _isWaiting ? null : _onSubmit,
                ),
                const SizedBox(height: 20),
                _TextLink(
                  label: AppStrings.acceptInviteBackToSignIn,
                  onTap: () => context.go(Routes.login),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Marca persistente con icono y texto, anunciada (R4, R10). La espera por
/// límite usa el color de aviso, no el de error (R7).
class _InlineMessage extends StatelessWidget {
  const _InlineMessage(this.text, {this.isWaiting = false});

  final String text;
  final bool isWaiting;

  @override
  Widget build(BuildContext context) {
    final Color color = isWaiting ? AppColors.warning : AppColors.errorLight;
    return Semantics(
      liveRegion: true,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Icon(
            isWaiting
                ? Icons.hourglass_empty_rounded
                : Icons.error_outline_rounded,
            size: 14,
            color: color,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              text,
              style: AppTypography.caption.copyWith(color: color),
            ),
          ),
        ],
      ),
    );
  }
}

class _TextLink extends StatelessWidget {
  const _TextLink({required this.label, required this.onTap});

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.centerLeft,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Align(
            alignment: Alignment.centerLeft,
            widthFactor: 1,
            child: Text(
              label,
              style: AppTypography.listValue.copyWith(
                fontSize: 13.5,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
