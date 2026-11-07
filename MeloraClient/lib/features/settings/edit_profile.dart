/// «Edit profile» (M24a-1b C3, D-334.4): nombre visible y foto. No tiene marco
/// propio; usa la hoja inferior en móvil y el diálogo en escritorio de
/// `showMeloraSheet`, con «Remove photo» dentro.
///
/// Elegir o quitar la foto sólo la deja preparada, con vista previa local en la
/// hoja; «Save» lo aplica todo (primero la foto, luego el nombre) y cerrar la
/// hoja lo descarta, como el editar-perfil de Spotify. Si la foto falla no se
/// envía el nombre. Los errores quedan en la hoja hasta el siguiente intento, y
/// un fallo de red o de servidor deja un aviso persistente (guía de feedback §3).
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

Future<void> showEditProfile(BuildContext context) {
  return showMeloraSheet<void>(
    context: context,
    title: AppStrings.editProfileTitle,
    cancelOnMobile: true,
    children: const <Widget>[EditProfileForm()],
  );
}

class EditProfileForm extends ConsumerStatefulWidget {
  const EditProfileForm({super.key});

  @override
  ConsumerState<EditProfileForm> createState() => _EditProfileFormState();
}

class _EditProfileFormState extends ConsumerState<EditProfileForm> {
  late final TextEditingController _name = TextEditingController(
    text: ref.read(sessionControllerProvider).user?.displayName ?? '',
  );

  bool _saving = false;

  /// Foto elegida y aún sin subir; sólo existe en esta hoja.
  Uint8List? _stagedPhoto;

  /// Quitar la foto actual queda pendiente hasta «Save».
  bool _removeStaged = false;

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

  Future<void> _changePhoto() async {
    if (_saving) {
      return;
    }
    Uint8List? bytes;
    bool tooLarge = false;
    try {
      bytes = await ref.read(avatarPickerProvider).pick();
    } on AvatarFileTooLarge {
      tooLarge = true;
    } catch (_) {
      if (mounted) {
        setState(() => _banner = AppStrings.editProfileFailed);
      }
      return;
    }
    if (!mounted || (bytes == null && !tooLarge)) {
      return;
    }
    if (tooLarge || bytes!.length > kMaxAvatarBytes) {
      setState(() {
        _photoError = AppStrings.editProfilePhotoTooLarge;
        _banner = null;
      });
      _announce(AppStrings.editProfilePhotoTooLarge);
      return;
    }
    setState(() {
      _stagedPhoto = bytes;
      _removeStaged = false;
      _photoError = null;
      _banner = null;
    });
  }

  void _removePhoto() {
    if (_saving) {
      return;
    }
    // Descarta la foto elegida y, si el servidor tiene una, prepara quitarla:
    // la vista previa regresa a la inicial.
    final bool hasServerPhoto =
        ref.read(sessionControllerProvider).user?.avatarVersion != null;
    setState(() {
      _stagedPhoto = null;
      _removeStaged = hasServerPhoto;
      _photoError = null;
      _banner = null;
    });
  }

  /// Aplica la foto preparada; `true` si no había nada o se aplicó.
  Future<bool> _applyPhoto(String baseUrl) async {
    final Uint8List? staged = _stagedPhoto;
    if (staged == null && !_removeStaged) {
      return true;
    }
    final ProfileRepository repository = ref.read(profileRepositoryProvider);
    // Se leen antes del `await`: la hoja puede cerrarse con la petición en
    // vuelo y el servidor ya habrá guardado la foto; la sesión debe seguirlo.
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final String? userId = ref.read(sessionControllerProvider).user?.id;
    if (userId == null) {
      // Sesión ya cerrada: sin esto «Saving…» quedaría fijo.
      setState(() {
        _saving = false;
        _banner = AppStrings.editProfileFailed;
      });
      _announce(AppStrings.editProfileFailed);
      return false;
    }
    final AvatarResult result = staged != null
        ? await repository.uploadAvatar(baseUrl: baseUrl, bytes: staged)
        : await repository.removeAvatar(baseUrl: baseUrl);
    String? photoError;
    String? banner;
    switch (result) {
      case AvatarUploaded(:final String version):
        session.setAvatarVersion(version, userId: userId);
        _stagedPhoto = null;
        return true;
      case AvatarRemoved():
        session.setAvatarVersion(null, userId: userId);
        _removeStaged = false;
        return true;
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
    if (!mounted) {
      toast.show(AppStrings.editProfileFailed);
      return false;
    }
    setState(() {
      _saving = false;
      _photoError = photoError;
      _banner = banner;
    });
    _announce((photoError ?? banner)!);
    return false;
  }

  Future<void> _save() async {
    if (_saving) {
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
    final bool nameChanged = (sent ?? user.username) != user.displayName;
    final bool photoChanged = _stagedPhoto != null || _removeStaged;
    if (!nameChanged && !photoChanged) {
      closeMeloraSheet(context);
      return;
    }
    setState(() {
      _saving = true;
      _nameError = null;
      _photoError = null;
      _banner = null;
    });
    // Capturados antes del primer `await` (ver `_applyPhoto`): tras cerrar la
    // hoja `ref` ya no se puede usar, pero la sesión y el aviso sí deben llegar.
    final ProfileRepository repository = ref.read(profileRepositoryProvider);
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    if (!await _applyPhoto(baseUrl)) {
      return;
    }
    if (nameChanged) {
      final ProfileUpdateResult result = await repository.updateDisplayName(
        baseUrl: baseUrl,
        displayName: sent,
      );
      if (result is! ProfileUpdated) {
        if (!mounted) {
          toast.show(
            photoChanged
                ? AppStrings.editProfilePhotoSavedNameNot
                : AppStrings.editProfileFailed,
          );
          return;
        }
        _showNameFailure(result, photoSaved: photoChanged);
        return;
      }
      session.setDisplayName(sent, userId: user.id);
    }
    toast.show(AppStrings.editProfileDone);
    if (mounted) {
      closeMeloraSheet(context);
    }
  }

  void _showNameFailure(
    ProfileUpdateResult result, {
    required bool photoSaved,
  }) {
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
    // La foto ya está guardada: el aviso genérico «Not saved» sería falso.
    if (photoSaved && banner != null) {
      banner = AppStrings.editProfilePhotoSavedNameNot;
    }
    setState(() {
      _saving = false;
      _nameError = nameError;
      _banner = banner;
    });
    _announce((nameError ?? banner)!);
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    // R11: con movimiento reducido no hay rueda; el texto «Saving…» basta.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final User? user = ref.watch(sessionControllerProvider).user;
    final bool hasPhoto =
        _stagedPhoto != null || (user?.avatarVersion != null && !_removeStaged);
    final String initialName = user == null
        ? ''
        : (user.displayName.isNotEmpty ? user.displayName : user.username);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Center(
          child: _stagedPhoto != null
              ? UserAvatar(
                  name: initialName,
                  size: 84,
                  imageBytes: _stagedPhoto,
                )
              : _removeStaged
              ? UserAvatar(name: initialName, size: 84)
              : CurrentUserAvatar(name: initialName, size: 84),
        ),
        const SizedBox(height: 14),
        SheetRow(
          title: AppStrings.editProfileChangePhoto,
          onTap: _saving ? null : _changePhoto,
        ),
        if (hasPhoto)
          SheetRow(
            title: AppStrings.editProfileRemovePhoto,
            destructive: true,
            onTap: _saving ? null : _removePhoto,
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
        Semantics(
          button: true,
          enabled: !_saving,
          excludeSemantics: true,
          label: _saving
              ? AppStrings.editProfileSaving
              : AppStrings.editProfileSave,
          onTap: _saving ? null : _save,
          child: GestureDetector(
          onTap: _saving ? null : _save,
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
        ),
      ],
    );
  }
}
