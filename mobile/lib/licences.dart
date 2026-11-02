import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// The piece artwork's licences, shown on the Licences page (Settings).
void registerLicences() {
  LicenseRegistry.addLicense(() async* {
    for (final (set, artist) in [('chessnut', 'Alexis Luengas'), ('fantasy', 'Maurizio Monge'),
        ('celtic', 'Maurizio Monge'), ('spatial', 'Maurizio Monge')]) {
      final text = await rootBundle.loadString('assets/pieces/$set/LICENSE.txt');
      yield LicenseEntryWithLineBreaks(['$set pieces ($artist)'], text);
    }
    yield const LicenseEntryWithLineBreaks(['papercut pieces (Nikolay Anzarov)'],
        'Papercut chess pieces by Nikolay Anzarov (https://nikoichu.itch.io/), licensed under '
        'Creative Commons Attribution 4.0 International (CC BY 4.0): '
        'https://creativecommons.org/licenses/by/4.0/. Used unmodified.');
  });
}
