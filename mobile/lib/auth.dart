import 'package:flutter/services.dart';
import 'package:flutter_web_auth_2/flutter_web_auth_2.dart';

import 'api.dart';
import 'config.dart';

/// What came of a sign-in.
sealed class SignInResult {}

class SignedIn extends SignInResult {}

class Cancelled extends SignInResult {}

/// The account signed in to already belongs to another Don't Blunder?? player:
/// offer to merge them (GET/POST `/api/account/merge/<token>`).
class MergeOffer extends SignInResult {
  final String token;
  MergeOffer(this.token);
}

class SignInFailed extends SignInResult {
  final String message;
  SignInFailed(this.message);
}

const _errors = {
  'expired': 'That sign-in took too long. Please try again.',
  'cancelled': 'Sign-in was cancelled.',
  'failed': "Sign-in didn't work. Please try again.",
};

/// Opens the browser to sign in with ``WebAuth``, which on iOS is
/// ASWebAuthenticationSession (Google won't sign in inside a web view).
typedef WebAuth = Future<String> Function(String url);

Future<String> _systemBrowser(String url) =>
    FlutterWebAuth2.authenticate(url: url, callbackUrlScheme: appScheme);

/// Sign in with ``provider`` (lichess, google, ...). The sign-in happens on the
/// website, tied to this app's player by a single-use link code, so a guest's
/// progress carries over, then the server sends us back to
/// dontblunder://auth?code=... (or ?merge=... or ?error=...).
Future<SignInResult> signIn(Api api, String provider, {WebAuth webAuth = _systemBrowser}) async {
  try {
    final code = (await api.post('/api/app/link-code'))['code'] as String;
    final start = Uri.parse('${api.base}/auth/$provider/login')
        .replace(queryParameters: {'app': code, 'next': '/profile'});
    final back = Uri.parse(await webAuth(start.toString()));
    final p = back.queryParameters;
    if (p['error'] != null) {
      return p['error'] == 'cancelled' ? Cancelled() : SignInFailed(_errors[p['error']] ?? _errors['failed']!);
    }
    if (p['merge'] != null) return MergeOffer(p['merge']!);
    if (p['code'] == null) return SignInFailed(_errors['failed']!);
    final token = (await api.post('/api/app/token', {'code': p['code']}))['token'] as String;
    await api.setToken(token);
    return SignedIn();
  } on PlatformException catch (e) {
    return e.code == 'CANCELED' ? Cancelled() : SignInFailed(_errors['failed']!);
  } on ApiError catch (e) {
    return SignInFailed(e.message);
  }
}
