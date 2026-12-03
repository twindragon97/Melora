// M30 idioma, tramo 16: registro de fusiones y portada de Administración
// (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart'
    show MergeUndoBlock;
import 'package:melora_client/domain/user.dart' show Role;
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  final DateTime mergedAt = DateTime(2026, 3, 5, 9, 7);

  test('registro de fusiones, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.mergeHistoryTitle, 'Historial de fusiones');
    expect(AppStrings.mergeHistoryEmptyTitle, 'Aún no hay fusiones');
    expect(AppStrings.mergeHistoryUndoMerge, 'Deshacer fusión');
    expect(
      AppStrings.mergeHistoryMeta(mergedAt, 'marta'),
      '5 mar 2026, 09:07 · marta',
    );
    expect(AppStrings.mergeShortDate(DateTime(2026, 12, 24)), '24 dic 2026');
    expect(
      AppStrings.mergeHistoryUndone(
        DateTime(2026, 1, 8, 10),
        DateTime(2026, 2, 1),
      ),
      'Deshecha el 8 ene',
    );
    expect(
      AppStrings.mergeHistoryUndone(
        DateTime(2026, 2, 1, 8),
        DateTime(2026, 2, 1, 20),
      ),
      'Deshecha hoy',
    );
    expect(
      AppStrings.mergeHistoryUndoneChip(mergedAt),
      '↶ Deshecha el 5 mar 2026',
    );
    expect(AppStrings.mergeHistoryKindTrack('Queen'), 'Pista · Queen');
    expect(
      AppStrings.mergeUndoBlockedNow(MergeUndoBlock.alreadyUndone, 'X'),
      'No se pudo deshacer. Esta fusión ya se deshizo.',
    );
    expect(
      AppStrings.mergeUndoBlockedReason(
        MergeUndoBlock.laterMerge,
        'Bohemian Rhapsody',
      ),
      'Deshaz antes la fusión posterior en «Bohemian Rhapsody»',
    );
    expect(
      AppStrings.mergeUndoBusy,
      'Melora está ocupada con estas pistas. Inténtalo de nuevo en un momento.',
    );
    expect(
      AppStrings.mergeDialogSide('Hey Jude', '5 mar 2026', 'con audio'),
      '«Hey Jude» (añadido el 5 mar 2026, con audio)',
    );
    expect(
      AppStrings.mergeDesktopArtistSideSummary(
        hasMusicBrainz: true,
        hasYoutube: true,
        tracks: 1,
      ),
      '1 pista, enlaces de MusicBrainz y YouTube Music',
    );
  });

  test('portada de Administración, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.adminUsersTitle, 'Usuarios y accesos');
    expect(AppStrings.adminUsersSub(1), '1 cuenta');
    expect(AppStrings.adminUsersSub(4), '4 cuentas');
    expect(AppStrings.roleLabel(Role.owner), 'Propietario');
    expect(AppStrings.roleLabel(Role.admin), 'Admin');
    expect(AppStrings.roleLabel(Role.listener), 'Oyente');
    expect(AppStrings.adminUsersRetry, 'Reintentar');
    expect(AppStrings.adminUsersColumnLastSeen, 'Visto por última vez');
  });

  test('el inglés sale idéntico en lo recompuesto', () {
    expect(
      AppStrings.mergeHistoryMeta(mergedAt, 'marta'),
      '5 Mar 2026, 09:07 · marta',
    );
    expect(
      AppStrings.mergeHistoryUndone(
        DateTime(2026, 1, 8, 10),
        DateTime(2026, 2, 1),
      ),
      'Undone 8 Jan',
    );
    expect(AppStrings.mergeHistoryUndone(mergedAt, mergedAt), 'Undone today');
    expect(
      AppStrings.mergeUndoBlockedNow(MergeUndoBlock.unknown, 'X'),
      "Couldn't undo: This merge can't be undone right now.",
    );
    expect(
      AppStrings.mergeUndoBlockedNow(MergeUndoBlock.audioChanged, 'X'),
      "Couldn't undo: «X» has new audio since the merge.",
    );
    expect(
      AppStrings.artistMergeUndoBusy,
      'Melora is busy with these artists. Try again in a moment.',
    );
    expect(
      AppStrings.mergeDialogSide('Hey Jude', '5 Mar 2026', 'with audio'),
      '«Hey Jude» (added 5 Mar 2026, with audio)',
    );
    expect(AppStrings.mergeAddedOn('5 Mar 2026'), 'Added 5 Mar 2026');
    expect(AppStrings.mergeHistoryUndoneChip(mergedAt), '↶ Undone 5 Mar 2026');
    expect(
      AppStrings.mergeDesktopArtistSideSummary(
        hasMusicBrainz: false,
        hasYoutube: true,
        tracks: 3,
      ),
      '3 tracks, YouTube Music link',
    );
    expect(AppStrings.adminUsersSub(1), '1 account');
    expect(AppStrings.adminUsersSub(4), '4 accounts');
    expect(AppStrings.roleLabel(Role.listener), 'Listener');
  });
}
