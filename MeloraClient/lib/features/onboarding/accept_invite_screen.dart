/// Aceptar una invitación sin sesión (M24a-3 C3, marco 04 de
/// `docs/design/m24a-mobile.html`).
///
/// Dos pasos en la misma ruta: pegar el código o el enlace (sin marco, con los
/// componentes del login) y, si `preview` dice que vale, el formulario del
/// marco 04. «Create account» llama a [onCreateAccount] (C4: las rutas pasan
/// [registerWithSession]) y, si hay sesión, va a Home como el login. Mientras
/// sea `null` el botón queda deshabilitado.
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
import '../../data/api/register_result.dart';
import '../../domain/username_rules.dart';
import '../../state/session_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/field_box.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import 'onboarding_widgets.dart';

typedef CreateAccountCallback =
    Future<RegisterResult> Function({
      required String code,
      required String username,
      required String password,
    });

/// El `onCreateAccount` de las dos rutas: registra por `SessionController`,
/// que termina en el mismo estado de sesión que un login.
Future<RegisterResult> registerWithSession(
  BuildContext context, {
  required String code,
  required String username,
  required String password,
}) {
  return ProviderScope.containerOf(context)
      .read(sessionControllerProvider.notifier)
      .register(code: code, username: username, password: password);
}

class AcceptInviteScreen extends ConsumerStatefulWidget {
  const AcceptInviteScreen({this.onCreateAccount, super.key});

  /// Registra la cuenta. `null` deja «Create account» deshabilitado.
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
  bool _isCreating = false;

  /// La cuenta existe pero no hay sesión: el camino es el login, no reintentar.
  bool _isSessionNotEstablished = false;
  String? _usernameError;
  String? _passwordError;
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

  Future<void> _onCreateAccount(InvitationPreviewValid invitation) async {
    final CreateAccountCallback? create = widget.onCreateAccount;
    if (create == null || _isCreating || _isWaiting) {
      return;
    }
    // El servidor no recorta: se recorta aquí y se valida con su misma regla,
    // para no gastar un intento del límite en un nombre que seguro falla.
    final String username = _usernameController.text.trim();
    if (!isValidUsername(username)) {
      setState(() => _usernameError = AppStrings.acceptInviteUsernameInvalid);
      return;
    }
    setState(() {
      _isCreating = true;
      _usernameError = null;
      _passwordError = null;
      _errorText = null;
      _isSessionNotEstablished = false;
    });
    final RegisterResult result = await create(
      code: invitation.code,
      username: username,
      password: _passwordController.text,
    );
    if (!mounted) {
      return;
    }
    if (result is RegisterSuccess) {
      context.go(Routes.home);
      return;
    }
    setState(() {
      _isCreating = false;
      switch (result) {
        case RegisterSuccess():
          break;
        case RegisterInvitationInvalid():
          // Vuelta al paso de pegar con el aviso, para probar otro código.
          _resetToPasteStep();
          _codeController.clear();
          _errorText = AppStrings.acceptInviteNoLongerValid;
        case RegisterUsernameInvalid():
          _usernameError = AppStrings.acceptInviteUsernameInvalid;
        case RegisterUsernameTaken():
          _usernameError = AppStrings.acceptInviteUsernameTaken;
        case RegisterPasswordPolicy(:final String message):
          _passwordError = message.isEmpty
              ? AppStrings.changePasswordPolicy
              : message;
        case RegisterRateLimited(:final Duration retryAfter):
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
        case RegisterUnavailable():
          _errorText = AppStrings.acceptInviteRegisterUnavailable;
        case RegisterFailure():
          _errorText = AppStrings.acceptInviteRegisterFailed;
        case RegisterSessionNotEstablished():
          _errorText = AppStrings.acceptInviteSessionNotEstablished;
          _isSessionNotEstablished = true;
      }
    });
  }

  void _useAnotherCode() => setState(_resetToPasteStep);

  void _resetToPasteStep() {
    _usernameError = null;
    _passwordError = null;
    // La espera por límite sigue en curso: el paso de pegar debe explicar
    // por qué «Continue» está deshabilitado.
    _errorText = _isWaiting ? AppStrings.acceptInviteRateLimited : null;
    _isSessionNotEstablished = false;
    _invitation = null;
    _usernameController.clear();
    _passwordController.clear();
    _confirmController.clear();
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
          autocorrect: false,
          enableSuggestions: false,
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
        !_isCreating &&
        !_isWaiting &&
        !_isSessionNotEstablished &&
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
          hasError: _usernameError != null,
          onChanged: (_) => setState(() => _usernameError = null),
        ),
        const SizedBox(height: 7),
        if (_usernameError != null)
          _InlineError(_usernameError!)
        else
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
          hasError: _passwordError != null,
          onChanged: (_) => setState(() => _passwordError = null),
        ),
        if (_passwordError != null) ...<Widget>[
          const SizedBox(height: 7),
          _InlineError(_passwordError!),
        ],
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
        if (_errorText != null) ...<Widget>[
          const SizedBox(height: 14),
          _InlineError(_errorText!, isWaiting: _isWaiting),
        ],
        const SizedBox(height: 22),
        PrimaryButton(
          label: _isCreating
              ? AppStrings.acceptInviteCreatingAccount
              : AppStrings.acceptInviteCreateAccount,
          size: ButtonSize.large,
          shell: shell,
          onPressed: canSubmit ? () => _onCreateAccount(invitation) : null,
        ),
        const SizedBox(height: 20),
        if (_isSessionNotEstablished)
          _TextLink(
            label: AppStrings.acceptInviteBackToSignIn,
            onTap: () => context.go(Routes.login),
          )
        else
          _TextLink(
            label: AppStrings.acceptInviteUseAnotherCode,
            onTap: _isCreating ? () {} : _useAnotherCode,
          ),
      ],
    );
  }
}

/// Marca persistente con icono y texto, anunciada (R4, R10). La espera por
/// límite usa el color de aviso, no el de error (R7).
class _InlineError extends StatelessWidget {
  const _InlineError(this.text, {this.isWaiting = false});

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
