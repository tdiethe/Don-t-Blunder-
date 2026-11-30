import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'pieces.dart';

/// Per-device choices: board, pieces, clock, sound. Like the website's, they
/// aren't stored on the server.
class Prefs extends ChangeNotifier {
  final SharedPreferences? _store;
  Prefs(this._store);

  static Future<Prefs> load() async {
    try {
      return Prefs(await SharedPreferences.getInstance());
    } catch (_) {
      return Prefs(null); // no storage (tests): defaults
    }
  }

  PieceSet get pieces => pieceSetFor(_store?.getString('pieces'));
  BoardTheme get board => boardThemeFor(_store?.getString('board'));
  String get clock => _store?.getString('clock') ?? 'varied';

  Future<void> _set(String key, String value) async {
    await _store?.setString(key, value);
    notifyListeners();
  }

  Future<void> setPieces(String key) => _set('pieces', key);
  Future<void> setBoard(String key) => _set('board', key);
  Future<void> setClock(String mode) => _set('clock', mode);
}

/// The clock choices the server accepts (see /api/puzzle/next).
const clockModes = {
  'varied': 'Varied (5–45 s)',
  '10': '10 seconds',
  '15': '15 seconds',
  '30': '30 seconds',
  '60': '60 seconds',
  'untimed': 'Untimed (rated as 2 minutes)',
  'adaptive': 'Adaptive',
};
