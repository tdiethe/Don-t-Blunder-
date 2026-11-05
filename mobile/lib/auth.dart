import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_web_auth_2/flutter_web_auth_2.dart';
import 'package:sign_in_with_apple/sign_in_with_apple.dart';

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

/// What Apple's sign-in sheet gives back: the identity token, a one-off code the
/// server exchanges for a token it revokes if the player deletes their account,
/// and the player's name (only the first time they sign in to this app).
typedef AppleCredential = ({String identityToken, String? code, String? name});

/// Shows Apple's sign-in sheet; ``hashedNonce`` goes into the identity token.
typedef AppleAuth = Future<AppleCredential?> Function(String hashedNonce);

Future<AppleCredential?> _appleSheet(String hashedNonce) async {
  try {
    final c = await SignInWithApple.getAppleIDCredential(
        scopes: [AppleIDAuthorizationScopes.fullName], nonce: hashedNonce);
    final name = [c.givenName, c.familyName].whereType<String>().join(' ').trim();
    return (identityToken: c.identityToken!, code: c.authorizationCode, name: name.isEmpty ? null : name);
  } on SignInWithAppleAuthorizationException catch (e) {
    if (e.code == AuthorizationErrorCode.canceled) return null;
    rethrow;
  }
}

String newNonce() {
  final r = Random.secure();
  return base64Url.encode(List<int>.generate(32, (_) => r.nextInt(256))).replaceAll('=', '');
}

/// Sign in with Apple (iOS): Apple's own sheet, no browser. The server checks
/// the identity token (POST /api/app/apple); like the other sign-ins, a guest's
/// progress carries over and someone else's account comes back as a merge offer.
Future<SignInResult> signInWithApple(Api api, {AppleAuth sheet = _appleSheet}) async {
  final nonce = newNonce();
  try {
    final cred = await sheet(sha256.convert(utf8.encode(nonce)).toString());
    if (cred == null) return Cancelled();
    final r = await api.post('/api/app/apple', {'identity_token': cred.identityToken, 'nonce': nonce, 'authorization_code': ?cred.code, 'name': ?cred.name});
    if (r['merge'] != null) return MergeOffer(r['merge'] as String);
    await api.setToken(r['token'] as String);
    return SignedIn();
  } on ApiError catch (e) {
    return SignInFailed(e.message);
  } catch (_) {
    return SignInFailed(_errors['failed']!);
  }
}
