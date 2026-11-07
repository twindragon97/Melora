/// «Edit profile» (M24a-1b C3, D-334.4): nombre visible y foto. No tiene marco
/// propio; usa la hoja inferior en móvil y el diálogo en escritorio de
/// `showMeloraSheet`, con «Remove photo» dentro.
///
/// La foto se sube o se quita en cuanto se elige (el avatar de la hoja y el de
/// la pantalla cambian en el sitio); el nombre se guarda con «Save». Los errores
/// de la foto y del nombre quedan en la hoja hasta el siguiente intento, y un
/// fallo de red o de servidor deja un aviso persistente (guía de feedback §3).
library;

import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/profile_repository.dart';
import '../../domain/user.dart';
import '../../state/avatar_picker.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/user_avatar.dart';
import '../onboarding/onboarding_widgets.dart';

/// El servidor rechaza más de 2 MiB (`413`); se comprueba antes para no subir
/// bytes que se van a descartar.
const int _maxAvatarBytes = 2 * 1024 * 1024;

Future<void> showEditProfile(BuildContext context) {
  return showMeloraSheet<void>(
    context: context,
    title: AppStrings.editProfileTitle,
    cancelOnMobile: true,
    children: const <Widget>[EditProfileForm()],
  );
}

enum _Busy { none, uploading, removing, saving }

class EditProfileForm extends ConsumerStatefulWidget {
  const EditProfileForm({super.key});

  @override
  ConsumerState<EditProfileForm> createState() => _EditProfileFormState();
}

class _EditProfileFormState extends ConsumerState<EditProfileForm> {
  late final TextEditingController _name = TextEditingController(
    text: ref.read(sessionControllerProvider).user?.displayName ?? '',
  );

  _Busy _busy = _Busy.none;
  String? _nameError;
  String? _photoError;

  /// Aviso persistente de red o servidor, hasta el siguiente intento.
  String? _banner;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  void _announce(String message) {
    SemanticsService.sendAnnouncement(
      View.of(context),
      message,
      Directionality.of(context),
    );
  }

  void _begin(_Busy busy) {
    setState(() {
      _busy = busy;
      _nameError = null;
      _photoError = null;
      _banner = null;
    });
  }

  Future<void> _changePhoto() async {
    if (_busy != _Busy.none) {
      return;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    _begin(_Busy.uploading);
    final Uint8List? bytes;
    try {
      bytes = await ref.read(avatarPickerProvider).pick();
    } catch (_) {
      if (mounted) {
        setState(() {
          _busy = _Busy.none;
          _banner = AppStrings.editProfileFailed;
        });
      }
      return;
    }
    if (!mounted) {
      return;
    }
    if (bytes == null) {
      setState(() => _busy = _Busy.none);
      return;
    }
    if (bytes.length > _maxAvatarBytes) {
      _finishPhoto(const AvatarTooLarge());
      return;
    }
    final AvatarResult result = await ref
        .read(profileRepositoryProvider)
        .uploadAvatar(baseUrl: baseUrl, bytes: bytes);
    if (mounted) {
      _finishPhoto(result);
    }
  }

  Future<void> _removePhoto() async {
    if (_busy != _Busy.none) {
      return;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    _begin(_Busy.removing);
    final AvatarResult result = await ref
        .read(profileRepositoryProvider)
        .removeAvatar(baseUrl: baseUrl);
    if (mounted) {
      _finishPhoto(result);
    }
  }

  void _finishPhoto(AvatarResult result) {
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    String? photoError;
    String? banner;
    switch (result) {
      case AvatarUploaded(:final String version):
        session.setAvatarVersion(version);
        _announce(AppStrings.editProfilePhotoUpdated);
      case AvatarRemoved():
        session.setAvatarVersion(null);
        _announce(AppStrings.editProfilePhotoRemoved);
      case AvatarTooLarge():
        photoError = AppStrings.editProfilePhotoTooLarge;
      case AvatarUnsupported():
        photoError = AppStrings.editProfilePhotoUnsupported;
      case AvatarTooManyPixels():
        photoError = AppStrings.editProfilePhotoTooManyPixels;
      case AvatarRateLimited():
        banner = AppStrings.editProfileRateLimited;
      case AvatarUnavailable():
        banner = AppStrings.editProfileUnavailable;
      case AvatarFailure():
        banner = AppStrings.editProfileFailed;
    }
    setState(() {
      _busy = _Busy.none;
      _photoError = photoError;
      _banner = banner;
    });
    final String? message = photoError ?? banner;
    if (message != null) {
      _announce(message);
    }
  }

  Future<void> _save() async {
    if (_busy != _Busy.none) {
      return;
    }
    final User? user = ref.read(sessionControllerProvider).user;
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (user == null || baseUrl == null) {
      return;
    }
    final String trimmed = _name.text.trim();
    // Vacío = restablecer al nombre de usuario; el servidor rechaza "".
    final String? sent = trimmed.isEmpty ? null : trimmed;
    if ((sent ?? user.username) == user.displayName) {
      closeMeloraSheet(context);
      return;
    }
    _begin(_Busy.saving);
    final ProfileUpdateResult result = await ref
        .read(profileRepositoryProvider)
        .updateDisplayName(baseUrl: baseUrl, displayName: sent);
    if (!mounted) {
      return;
    }
    if (result is ProfileUpdated) {
      ref.read(sessionControllerProvider.notifier).setDisplayName(sent);
      ref
          .read(toastControllerProvider.notifier)
          .show(AppStrings.editProfileDone);
      closeMeloraSheet(context);
      return;
    }
    String? nameError;
    String? banner;
    switch (result) {
      case ProfileNameInvalid():
        nameError = AppStrings.editProfileNameInvalid;
      case ProfileRateLimited():
        banner = AppStrings.editProfileRateLimited;
      case ProfileUnavailable():
        banner = AppStrings.editProfileUnavailable;
      default:
        banner = AppStrings.editProfileFailed;
    }
    setState(() {
      _busy = _Busy.none;
      _nameError = nameError;
      _banner = banner;
    });
    _announce((nameError ?? banner)!);
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final User? user = ref.watch(sessionControllerProvider).user;
    final bool hasPhoto = user?.avatarVersion != null;
    final String initialName = user == null
        ? ''
        : (user.displayName.isNotEmpty ? user.displayName : user.username);
    final bool busy = _busy != _Busy.none;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Center(child: CurrentUserAvatar(name: initialName, size: 84)),
        const SizedBox(height: 14),
        if (_busy == _Busy.uploading || _busy == _Busy.removing)
          _Progress(
            label: _busy == _Busy.uploading
                ? AppStrings.editProfileUploading
                : AppStrings.editProfileRemoving,
          ),
        SheetRow(
          title: AppStrings.editProfileChangePhoto,
          onTap: busy ? null : _changePhoto,
        ),
        if (hasPhoto)
          SheetRow(
            title: AppStrings.editProfileRemovePhoto,
            destructive: true,
            onTap: busy ? null : _removePhoto,
          ),
        if (_photoError != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 8, left: 4),
            child: Semantics(
              liveRegion: true,
              child: Text(
                _photoError!,
                style: AppTypography.caption.copyWith(color: AppColors.error),
              ),
            ),
          ),
        const SizedBox(height: 6),
        MeloraTextField(
          label: AppStrings.editProfileName,
          controller: _name,
          errorText: _nameError,
          onChanged: (_) => setState(() => _nameError = null),
        ),
        if (_nameError == null)
          const Padding(
            padding: EdgeInsets.only(top: 6, left: 4),
            child: Text(
              AppStrings.editProfileNameHint,
              style: AppTypography.caption,
            ),
          ),
        if (_banner != null) ...<Widget>[
          const SizedBox(height: 12),
          StatusBanner(
            color: AppColors.error,
            icon: Icons.error_outline,
            title: _banner!,
            announce: true,
          ),
        ],
        const SizedBox(height: 16),
        GestureDetector(
          onTap: busy ? null : _save,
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
                if (_busy == _Busy.saving) ...<Widget>[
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
                  _busy == _Busy.saving
                      ? AppStrings.editProfileSaving
                      : AppStrings.editProfileSave,
                  style: AppTypography.button.copyWith(
                    color: AppColors.textPrimary,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// Espera con texto y un indicador indeterminado: no se parece a una pausa ni
/// a un fallo.
class _Progress extends StatelessWidget {
  const _Progress({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Semantics(
        liveRegion: true,
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: <Widget>[
            const SizedBox(
              width: 14,
              height: 14,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
            const SizedBox(width: 8),
            Text(label, style: AppTypography.caption),
          ],
        ),
      ),
    );
  }
}
