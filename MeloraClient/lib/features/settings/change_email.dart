/// «Change email» (marco 09b del móvil y D09b de escritorio de
/// `docs/design/m24a-*.html`), conectado a `PATCH /api/v1/me/email`.
///
/// La contraseña errónea es un `403` y no cierra la sesión: queda bajo su campo
/// y, además, un aviso persistente («Email not changed...») que no se va hasta
/// el siguiente intento (R3 de la guía de feedback). Un correo vacío lo quita.
library;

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
import '../../data/api/change_email_result.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/strings/app_strings.dart';
import '../onboarding/onboarding_widgets.dart';
import '../profile/sub_page.dart';

/// Pantalla móvil (marco 09b): una subvista con el formulario.
class ChangeEmailScreen extends ConsumerWidget {
  const ChangeEmailScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return SubPage(
      title: _titleFor(ref),
      children: <Widget>[ChangeEmailForm(onDone: () => context.pop())],
    );
  }
}

String _titleFor(WidgetRef ref) {
  final String email = ref.read(sessionControllerProvider).user?.email ?? '';
  return email.isEmpty
      ? AppStrings.accountAddEmail
      : AppStrings.accountChangeEmail;
}

/// Diálogo de escritorio (D09b), con «Cancel» y el botón de guardar.
Future<void> showChangeEmailDialog(BuildContext context) {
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
                    Consumer(
                      builder: (BuildContext _, WidgetRef ref, Widget? _) =>
                          Text(
                            _titleFor(ref),
                            style: AppTypography.sheetTitle.copyWith(
                              fontSize: 20,
                              letterSpacing: -0.6,
                            ),
                          ),
                    ),
                    const SizedBox(height: 16),
                    ChangeEmailForm(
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

class ChangeEmailForm extends ConsumerStatefulWidget {
  const ChangeEmailForm({required this.onDone, this.onCancel, super.key});

  /// Tras el éxito: vuelta atrás (pantalla) o cierre (diálogo).
  final VoidCallback onDone;

  /// Solo el diálogo de escritorio tiene «Cancel».
  final VoidCallback? onCancel;

  @override
  ConsumerState<ChangeEmailForm> createState() => _ChangeEmailFormState();
}

class _ChangeEmailFormState extends ConsumerState<ChangeEmailForm> {
  final TextEditingController _email = TextEditingController();
  final TextEditingController _password = TextEditingController();

  String? _emailError;
  String? _passwordError;

  /// Aviso persistente: sigue ahí hasta que empieza el siguiente intento.
  String? _banner;
  bool _saving = false;

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_saving) {
      return;
    }
    if (_password.text.isEmpty) {
      setState(() {
        _passwordError = AppStrings.changeEmailPasswordRequired;
        _banner = null;
      });
      _announce(AppStrings.changeEmailPasswordRequired);
      return;
    }

    setState(() {
      _saving = true;
      _emailError = null;
      _passwordError = null;
      _banner = null;
    });
    final String trimmed = _email.text.trim();
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    // Se leen antes del `await`: la hoja puede cerrarse (atrás, scrim) con la
    // petición en vuelo y el servidor ya habrá guardado el cambio, así que la
    // sesión y el aviso no pueden depender de que este formulario siga montado.
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final String? userId = ref.read(sessionControllerProvider).user?.id;
    final ChangeEmailResult result = baseUrl == null || userId == null
        ? const ChangeEmailFailure()
        : await ref
              .read(authRepositoryProvider)
              .changeEmail(
                baseUrl: baseUrl,
                currentPassword: _password.text,
                email: trimmed.isEmpty ? null : trimmed,
              );
    if (result is ChangeEmailSuccess && userId != null) {
      session.setEmail(trimmed, userId: userId);
      toast.show(
        trimmed.isEmpty
            ? AppStrings.changeEmailRemoved
            : AppStrings.changeEmailDone,
      );
      if (mounted) {
        widget.onDone();
      }
      return;
    }
    if (!mounted) {
      toast.show(AppStrings.changeEmailNotChanged);
      return;
    }
    setState(() {
      _saving = false;
      switch (result) {
        case ChangeEmailWrongPassword():
          _passwordError = AppStrings.changeEmailWrongPassword;
          _banner = AppStrings.changeEmailNotChanged;
        case ChangeEmailInvalid():
          _emailError = AppStrings.changeEmailInvalid;
        case ChangeEmailTaken():
          _emailError = AppStrings.changeEmailTaken;
        case ChangeEmailRateLimited():
          _banner = AppStrings.changeEmailRateLimited;
        case ChangeEmailUnavailable():
          _banner = AppStrings.changeEmailUnavailable;
        default:
          _banner = AppStrings.changeEmailFailed;
      }
    });
    // El aviso es una región viva y ya lo anuncia; solo los errores de campo
    // necesitan anuncio propio.
    if (_banner == null) {
      _announce(_emailError!);
    }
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
          label: AppStrings.changeEmailNew,
          controller: _email,
          errorText: _emailError,
          keyboardType: TextInputType.emailAddress,
          onChanged: (_) => setState(() => _emailError = null),
        ),
        if (_emailError == null)
          const Padding(
            padding: EdgeInsets.only(top: 6, left: 4),
            child: Text(
              AppStrings.changeEmailHint,
              style: AppTypography.caption,
            ),
          ),
        const SizedBox(height: 14),
        MeloraTextField(
          label: AppStrings.changePasswordCurrent,
          controller: _password,
          obscureText: true,
          errorText: _passwordError,
          onChanged: (_) => setState(() => _passwordError = null),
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
    // R11: con movimiento reducido no hay rueda; el texto «Saving…» basta.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Semantics(
      button: true,
      enabled: !_saving,
      excludeSemantics: true,
      label: _saving
          ? AppStrings.changeEmailSaving
          : AppStrings.changeEmailSave,
      onTap: _saving ? null : _submit,
      child: GestureDetector(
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
            if (_saving && !reduceMotion) ...<Widget>[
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
                  ? AppStrings.changeEmailSaving
                  : AppStrings.changeEmailSave,
              style: AppTypography.button.copyWith(
                color: AppColors.textPrimary,
              ),
            ),
          ],
        ),
      ),
      ),
    );
  }
}
