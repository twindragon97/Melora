/// «Change password» (marco 10 del móvil y D10 de escritorio de
/// `docs/design/m24a-*.html`), conectado a `POST /api/v1/me/password`.
///
/// Los errores del servidor quedan **bajo el campo** al que se refieren y se
/// mantienen hasta que el usuario edita ese campo (R4 de la guía de feedback):
/// la contraseña actual errónea es un `403` y no cierra la sesión, y la
/// política incumplida llega con el texto del servidor.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/auth_repository.dart';
import '../../data/api/change_password_result.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

/// Pantalla móvil (marco 10): una subvista con el formulario.
class ChangePasswordScreen extends StatelessWidget {
  const ChangePasswordScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return SubPage(
      title: AppStrings.accountChangePassword,
      children: <Widget>[ChangePasswordForm(onDone: () => context.pop())],
    );
  }
}

/// Diálogo de escritorio (D10), con «Cancel» y el botón de guardar.
Future<void> showChangePasswordDialog(BuildContext context) {
  return showDialog<void>(
    context: context,
    useRootNavigator: true,
    barrierColor: AppColors.sheetScrim,
    builder: (BuildContext dialogContext) {
      return Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 440),
          child: Material(
            type: MaterialType.transparency,
            child: Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: AppColors.surface,
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: AppColors.cardBorder),
              ),
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    Text(
                      AppStrings.accountChangePassword,
                      style: AppTypography.sheetTitle.copyWith(
                        fontSize: 20,
                        letterSpacing: -0.6,
                      ),
                    ),
                    const SizedBox(height: 16),
                    ChangePasswordForm(
                      onDone: () => Navigator.of(dialogContext).pop(),
                      onCancel: () => Navigator.of(dialogContext).pop(),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      );
    },
  );
}

class ChangePasswordForm extends ConsumerStatefulWidget {
  const ChangePasswordForm({required this.onDone, this.onCancel, super.key});

  /// Tras el éxito: vuelta atrás (pantalla) o cierre (diálogo).
  final VoidCallback onDone;

  /// Solo el diálogo de escritorio tiene «Cancel».
  final VoidCallback? onCancel;

  @override
  ConsumerState<ChangePasswordForm> createState() => _ChangePasswordFormState();
}

class _ChangePasswordFormState extends ConsumerState<ChangePasswordForm> {
  final TextEditingController _current = TextEditingController();
  final TextEditingController _new = TextEditingController();
  final TextEditingController _confirm = TextEditingController();

  String? _currentError;
  String? _newError;
  String? _confirmError;
  String? _generalError;
  bool _saving = false;

  @override
  void dispose() {
    _current.dispose();
    _new.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_saving) {
      return;
    }
    // Validación local: sin petición si no hay nada que enviar o la
    // confirmación no coincide.
    final String? currentError = _current.text.isEmpty
        ? AppStrings.changePasswordCurrentRequired
        : null;
    final String? confirmError = _new.text == _confirm.text
        ? null
        : AppStrings.changePasswordMismatch;
    if (currentError != null || confirmError != null) {
      setState(() {
        _currentError = currentError;
        _newError = null;
        _confirmError = confirmError;
        _generalError = null;
      });
      _announce(currentError ?? confirmError!);
      return;
    }

    setState(() {
      _saving = true;
      _currentError = null;
      _newError = null;
      _confirmError = null;
      _generalError = null;
    });
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final ChangePasswordResult result = baseUrl == null
        ? const ChangePasswordFailure()
        : await ref
              .read(authRepositoryProvider)
              .changePassword(
                baseUrl: baseUrl,
                currentPassword: _current.text,
                newPassword: _new.text,
              );
    if (!mounted) {
      return;
    }
    if (result is ChangePasswordSuccess) {
      // El servidor revoca las demás sesiones al cambiar la contraseña: la
      // lista de la pantalla de cuenta se actualiza en el sitio, sin esperar a
      // que el usuario salga y vuelva a entrar. Se lee el notifier antes de
      // `onDone`, que desmonta este formulario.
      unawaited(
        ref.read(sessionControllerProvider.notifier).refreshActiveSessions(),
      );
      ref
          .read(toastControllerProvider.notifier)
          .show(AppStrings.changePasswordDone);
      widget.onDone();
      return;
    }
    setState(() {
      _saving = false;
      switch (result) {
        case ChangePasswordWrongCurrent():
          _currentError = AppStrings.changePasswordWrongCurrent;
        case ChangePasswordPolicyViolation():
          // El `detail` del servidor viene en español y no trae una causa
          // estable, así que no se muestra: texto propio y genérico.
          _newError = AppStrings.changePasswordPolicy;
        case ChangePasswordRateLimited():
          _generalError = AppStrings.changePasswordRateLimited;
        default:
          _generalError = AppStrings.changePasswordFailed;
      }
    });
    _announce(_currentError ?? _newError ?? _generalError!);
  }

  void _announce(String message) {
    SemanticsService.sendAnnouncement(
      View.of(context),
      message,
      Directionality.of(context),
    );
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        MeloraTextField(
          label: AppStrings.changePasswordCurrent,
          controller: _current,
          obscureText: true,
          errorText: _currentError,
          onChanged: (_) => setState(() => _currentError = null),
        ),
        const SizedBox(height: 14),
        MeloraTextField(
          label: AppStrings.changePasswordNew,
          controller: _new,
          obscureText: true,
          errorText: _newError,
          onChanged: (_) => setState(() {
            _newError = null;
            _confirmError = null;
          }),
        ),
        if (_newError == null)
          const Padding(
            padding: EdgeInsets.only(top: 6, left: 4),
            child: Text(
              AppStrings.changePasswordHint,
              style: AppTypography.caption,
            ),
          ),
        const SizedBox(height: 14),
        MeloraTextField(
          label: AppStrings.changePasswordConfirm,
          controller: _confirm,
          obscureText: true,
          errorText: _confirmError,
          onChanged: (_) => setState(() => _confirmError = null),
        ),
        const SizedBox(height: 16),
        const Text(
          AppStrings.changePasswordSignedOutNote,
          style: AppTypography.caption,
        ),
        if (_generalError != null) ...<Widget>[
          const SizedBox(height: 12),
          Semantics(
            liveRegion: true,
            child: Text(
              _generalError!,
              style: AppTypography.caption.copyWith(color: AppColors.error),
            ),
          ),
        ],
        const SizedBox(height: 18),
        Row(
          mainAxisAlignment: MainAxisAlignment.end,
          children: <Widget>[
            if (widget.onCancel != null) ...<Widget>[
              TextButton(
                onPressed: _saving ? null : widget.onCancel,
                child: const Text(AppStrings.cancel),
              ),
              const SizedBox(width: 8),
            ],
            if (widget.onCancel == null)
              Expanded(child: _saveButton(shell))
            else
              _saveButton(shell),
          ],
        ),
      ],
    );
  }

  Widget _saveButton(MeloraShell shell) {
    return GestureDetector(
      onTap: _saving ? null : _submit,
      child: Container(
        height: 48,
        padding: const EdgeInsets.symmetric(horizontal: 22),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          gradient: AppGradients.primary(shell),
          borderRadius: BorderRadius.circular(14),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            if (_saving) ...<Widget>[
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
              _saving
                  ? AppStrings.changePasswordSaving
                  : AppStrings.changePasswordSave,
              style: AppTypography.button.copyWith(
                color: AppColors.textPrimary,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
