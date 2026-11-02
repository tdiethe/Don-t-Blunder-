import 'dart:io' show Platform;

/// The server. Build against another with
/// `flutter run --dart-define=API_BASE=http://192.168.1.10:8000`.
const apiBase = String.fromEnvironment('API_BASE', defaultValue: 'https://don-t-blunder.vercel.app');

/// The URL scheme the server sends sign-in results back to (dontblunder://auth?...).
const appScheme = 'dontblunder';

/// Apple's rules don't allow a donate link in an iOS app (it would count as an
/// in-app purchase), so the iOS build leaves it out.
bool get showDonate => !Platform.isIOS;
