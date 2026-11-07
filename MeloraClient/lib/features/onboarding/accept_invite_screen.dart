/// Aceptar una invitación sin sesión (M24a-3 C3, marco 04 de
/// `docs/design/m24a-mobile.html`).
///
/// Dos pasos en la misma ruta: pegar el código o el enlace (sin marco, con los
/// componentes del login) y, si `preview` dice que vale, el formulario del
/// marco 04. El formulario aún no envía nada: el registro es C4, que inyecta
/// [onCreateAccount]. Mientras sea `null` el botón queda deshabilitado.
///
/// Escritorio no tiene marco propio (D-334): es el mismo flujo dentro de
/// `DesktopOnboardingFrame`.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/invitation_code.dart';
import '../../data/api/invitation_preview.dart';
import '../../data/api/invitations_repository.dart';
import '../../state/session_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/field_box.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import 'onboarding_widgets.dart';

typedef CreateAccountCallback =
    void Function({
      required String code,
      required String username,
      required String password,
    });

class AcceptInviteScreen extends ConsumerStatefulWidget {
  const AcceptInviteScreen({this.onCreateAccount, super.key});

  /// C4 lo conecta al registro. `null` deja «Create account» deshabilitado.
  final CreateAccountCallback? onCreateAccount;

  @override
  ConsumerState<AcceptInviteScreen> createState() => _AcceptInviteScreenState();
}

class _AcceptInviteScreenState extends ConsumerState<AcceptInviteScreen> {
  final TextEditingController _codeController = TextEditingController();
  final TextEditingController _usernameController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  final TextEditingController _confirmController = TextEditingController();

  bool _isChecking = false;
  String? _errorText;

  /// La espera por `429` no es un error del código: no marca el campo.
  bool _isWaiting = false;
  Timer? _waitTimer;
  InvitationPreviewValid? _invitation;

  @override
  void dispose() {
    _waitTimer?.cancel();
    _codeController.dispose();
    _usernameController.dispose();
    _passwordController.dispose();
    _confirmController.dispose();
    super.dispose();
  }

  Future<void> _onContinue() async {
    if (_isChecking || _isWaiting) {
      return;
    }
    final String? code = normalizeInviteCode(_codeController.text);
    if (code == null) {
      setState(() {
        _errorText = AppStrings.acceptInviteInvalidCode;
      });
      return;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      setState(() => _errorText = AppStrings.acceptInviteUnreachable);
      return;
    }
    setState(() {
      _isChecking = true;
      _errorText = null;
    });
    final InvitationPreviewResult result = await ref
        .read(invitationsRepositoryProvider)
        .preview(baseUrl: baseUrl, code: code);
    if (!mounted) {
      return;
    }
    setState(() {
      _isChecking = false;
      switch (result) {
        case InvitationPreviewValid():
          _invitation = result;
        case InvitationPreviewInvalid(:final InvitationInvalidReason? reason):
          _errorText = switch (reason) {
            InvitationInvalidReason.expired ||
            InvitationInvalidReason.revoked =>
              AppStrings.acceptInviteExpiredOrRevoked,
            InvitationInvalidReason.used => AppStrings.acceptInviteAlreadyUsed,
            null => AppStrings.acceptInviteInvalidCode,
          };
        case InvitationPreviewRateLimited(:final Duration retryAfter):
          _errorText = AppStrings.acceptInviteRateLimited;
          _isWaiting = true;
          _waitTimer?.cancel();
          _waitTimer = Timer(retryAfter, () {
            if (mounted) {
              setState(() {
                _isWaiting = false;
                _errorText = null;
              });
            }
          });
        case InvitationPreviewFailure():
          _errorText = AppStrings.acceptInviteUnreachable;
      }
    });
  }

  void _useAnotherCode() {
    setState(() {
      _invitation = null;
      _usernameController.clear();
      _passwordController.clear();
      _confirmController.clear();
    });
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final InvitationPreviewValid? invitation = _invitation;
    return Scaffold(
      backgroundColor: AppColors.app,
      body: OnboardingBackground(
        glow: AppColors.pink.withValues(alpha: 0.14),
        child: SafeArea(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(26, 62, 26, 40),
            child: invitation == null
                ? _buildPasteStep(shell)
                : _buildFormStep(shell, invitation),
          ),
        ),
      ),
    );
  }

  Widget _buildPasteStep(MeloraShell shell) {
    final bool hasError = _errorText != null && !_isWaiting;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        const Text(
          AppStrings.acceptInvitePasteTitle,
          style: AppTypography.display,
        ),
        const SizedBox(height: 10),
        Text(
          AppStrings.acceptInvitePasteLead,
          style: AppTypography.lead.copyWith(height: 1.5),
        ),
        const SizedBox(height: 24),
        const FieldLabel(AppStrings.acceptInviteCodeLabel),
        const SizedBox(height: 8),
        FieldBox(
          controller: _codeController,
          autofocus: true,
          hasError: hasError,
          onSubmitted: (_) => _onContinue(),
        ),
        if (_errorText != null) ...<Widget>[
          const SizedBox(height: 12),
          // Marca persistente junto al campo y anunciada (R4, R10). La espera
          // por límite usa el color de aviso, no el de error (R7).
          Semantics(
            liveRegion: true,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Icon(
                  _isWaiting
                      ? Icons.hourglass_empty_rounded
                      : Icons.error_outline_rounded,
                  size: 16,
                  color: _isWaiting ? AppColors.warning : AppColors.errorLight,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _errorText!,
                    style: AppTypography.caption.copyWith(
                      color: _isWaiting
                          ? AppColors.warning
                          : AppColors.errorLight,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
        const SizedBox(height: 24),
        PrimaryButton(
          label: _isChecking
              ? AppStrings.acceptInviteChecking
              : AppStrings.acceptInviteContinue,
          size: ButtonSize.large,
          shell: shell,
          isLoading: _isChecking,
          onPressed: _isWaiting ? null : _onContinue,
        ),
        const SizedBox(height: 20),
        _TextLink(
          label: AppStrings.acceptInviteBackToSignIn,
          onTap: () => context.go(Routes.login),
        ),
      ],
    );
  }

  Widget _buildFormStep(MeloraShell shell, InvitationPreviewValid invitation) {
    final String roleLabel = invitation.offeredRole == InvitationRole.admin
        ? AppStrings.acceptInviteRoleAdmin
        : AppStrings.acceptInviteRoleUser;
    final bool passwordsMismatch =
        _confirmController.text.isNotEmpty &&
        _confirmController.text != _passwordController.text;
    final bool canSubmit =
        widget.onCreateAccount != null &&
        _usernameController.text.trim().isNotEmpty &&
        _passwordController.text.isNotEmpty &&
        _confirmController.text == _passwordController.text;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Align(
          alignment: Alignment.centerLeft,
          child: Container(
            width: 48,
            height: 48,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              gradient: AppGradients.cssLinear(
                140,
                const <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
                const <double>[0, 0.55, 1],
              ),
              borderRadius: BorderRadius.circular(14),
            ),
            child: const Text(
              'M',
              style: TextStyle(
                fontFamily: AppTypography.fontFamily,
                fontSize: 20,
                fontWeight: FontWeight.w800,
                color: AppColors.textPrimary,
              ),
            ),
          ),
        ),
        const SizedBox(height: 8),
        Text(
          AppStrings.acceptInviteJoinTitle(invitation.serverName),
          style: AppTypography.display.copyWith(fontSize: 26),
        ),
        const SizedBox(height: 8),
        Text.rich(
          TextSpan(
            style: AppTypography.lead.copyWith(fontSize: 13.5),
            children: <InlineSpan>[
              TextSpan(
                text: AppStrings.acceptInviteInvitedYouAs(
                  invitation.inviterDisplayName,
                  isAdmin: invitation.offeredRole == InvitationRole.admin,
                ),
              ),
              TextSpan(
                text: roleLabel,
                style: const TextStyle(
                  color: AppColors.textPrimary,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const TextSpan(text: '. ${AppStrings.acceptInviteChooseSignIn}'),
            ],
          ),
        ),
        const SizedBox(height: 22),
        const FieldLabel(AppStrings.loginUsernameLabel),
        const SizedBox(height: 7),
        FieldBox(
          controller: _usernameController,
          autofocus: true,
          onChanged: (_) => setState(() {}),
        ),
        const SizedBox(height: 7),
        const Text(
          AppStrings.acceptInviteUsernameHint,
          style: AppTypography.caption,
        ),
        const SizedBox(height: 14),
        const FieldLabel(AppStrings.acceptInvitePasswordLabel),
        const SizedBox(height: 7),
        FieldBox(
          controller: _passwordController,
          obscureText: true,
          onChanged: (_) => setState(() {}),
        ),
        const SizedBox(height: 14),
        const FieldLabel(AppStrings.acceptInviteConfirmLabel),
        const SizedBox(height: 7),
        FieldBox(
          controller: _confirmController,
          obscureText: true,
          hasError: passwordsMismatch,
          onChanged: (_) => setState(() {}),
        ),
        if (passwordsMismatch) ...<Widget>[
          const SizedBox(height: 7),
          Semantics(
            liveRegion: true,
            child: Row(
              children: <Widget>[
                const Icon(
                  Icons.error_outline_rounded,
                  size: 14,
                  color: AppColors.errorLight,
                ),
                const SizedBox(width: 6),
                Text(
                  AppStrings.acceptInvitePasswordsDoNotMatch,
                  style: AppTypography.caption.copyWith(
                    color: AppColors.errorLight,
                  ),
                ),
              ],
            ),
          ),
        ],
        const SizedBox(height: 22),
        PrimaryButton(
          label: AppStrings.acceptInviteCreateAccount,
          size: ButtonSize.large,
          shell: shell,
          onPressed: canSubmit
              ? () => widget.onCreateAccount!(
                  code: invitation.code,
                  username: _usernameController.text.trim(),
                  password: _passwordController.text,
                )
              : null,
        ),
        const SizedBox(height: 20),
        _TextLink(
          label: AppStrings.acceptInviteUseAnotherCode,
          onTap: _useAnotherCode,
        ),
      ],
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
