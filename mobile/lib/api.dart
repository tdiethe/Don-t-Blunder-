import 'dart:convert';
import 'dart:io' show Platform;

import 'package:cupertino_http/cupertino_http.dart';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'config.dart';

class ApiError implements Exception {
  final int status;
  final String message;

  /// Technical detail for a "Details" section (what failed, and how).
  final String? details;
  ApiError(this.status, this.message, [this.details]);

  @override
  String toString() => message;
}

/// Where the session token lives: the Keychain on iOS, the Keystore on Android.
abstract class TokenStore {
  Future<String?> read();
  Future<void> write(String token);
  Future<void> clear();
}

class SecureTokenStore implements TokenStore {
  static const _key = 'session_token';
  final _storage = const FlutterSecureStorage();

  @override
  Future<String?> read() => _storage.read(key: _key);
  @override
  Future<void> write(String token) => _storage.write(key: _key, value: token);
  @override
  Future<void> clear() => _storage.delete(key: _key);
}

class MemoryTokenStore implements TokenStore {
  String? token;
  MemoryTokenStore([this.token]);
  @override
  Future<String?> read() async => token;
  @override
  Future<void> write(String t) async => token = t;
  @override
  Future<void> clear() async => token = null;
}

/// On iOS, Apple's own networking (NSURLSession), as Safari uses: it follows
/// the phone's proxy settings and trusts the certificates the phone trusts (on
/// a work network that inspects traffic, Dart's own HTTP client fails with
/// CERTIFICATE_VERIFY_FAILED). Elsewhere, Dart's.
http.Client platformClient() {
  if (Platform.isIOS || Platform.isMacOS) return CupertinoClient.defaultSessionConfiguration();
  return http.Client();
}

/// The server's JSON API, with the app's session token as a bearer token.
///
/// A fresh install starts as a guest (POST /api/app/session), like a first visit
/// to the website. If the server says the session has ended (401), the app
/// starts a new guest session and tells the UI ([sessionEnded]).
class Api extends ChangeNotifier {
  final String base;
  final http.Client client;
  final TokenStore store;
  String? _token;
  Map<String, dynamic>? me;
  bool sessionEnded = false;

  Api({this.base = apiBase, http.Client? client, TokenStore? store})
      : client = client ?? platformClient(),
        store = store ?? SecureTokenStore();

  bool get signedIn => me?['signed_in'] == true;

  Future<String> _ensureToken() async {
    _token ??= await store.read();
    if (_token == null) {
      final r = await _send('POST', '/api/app/session', null, auth: false);
      _token = r['token'] as String;
      await store.write(_token!);
    }
    return _token!;
  }

  Future<void> setToken(String token) async {
    _token = token;
    await store.write(token);
    await refreshMe();
  }

  Future<Map<String, dynamic>> refreshMe() async {
    final r = await get('/api/me');
    me = r['user'] as Map<String, dynamic>;
    notifyListeners();
    return me!;
  }

  void updateMe(Map<String, dynamic>? user) {
    if (user == null) return;
    me = {...?me, ...user};
    notifyListeners();
  }

  Future<Map<String, dynamic>> get(String path) => _call('GET', path, null);
  Future<Map<String, dynamic>> post(String path, [Object? body]) => _call('POST', path, body ?? {});

  Future<dynamic> getAny(String path) async {
    await _ensureToken();
    return _send('GET', path, null);
  }

  Future<Map<String, dynamic>> _call(String method, String path, Object? body) async {
    await _ensureToken();
    try {
      return await _send(method, path, body) as Map<String, dynamic>;
    } on ApiError catch (e) {
      if (e.status != 401) rethrow;
      // The session ended (signed out elsewhere, or deleted): carry on as a new guest.
      await store.clear();
      _token = null;
      sessionEnded = true;
      await _ensureToken();
      final out = await _send(method, path, body) as Map<String, dynamic>;
      if (path != '/api/me') await refreshMe();
      return out;
    }
  }

  Future<dynamic> _send(String method, String path, Object? body, {bool auth = true}) async {
    final headers = {
      'Accept': 'application/json',
      if (body != null) 'Content-Type': 'application/json',
      if (auth && _token != null) 'Authorization': 'Bearer $_token',
    };
    final uri = Uri.parse('$base$path');
    final http.Response r;
    try {
      r = method == 'GET'
          ? await client.get(uri, headers: headers)
          : await client.post(uri, headers: headers, body: jsonEncode(body));
    } catch (e) {
      // The details say where we were calling, with which HTTP client, and what
      // went wrong, so a screenshot is enough to tell a network problem from a bug.
      throw ApiError(0, "Couldn't reach the server. Check your connection and try again.",
          '$method $uri\n(${client.runtimeType}) $e');
    }
    dynamic data;
    try {
      data = jsonDecode(utf8.decode(r.bodyBytes));
    } catch (_) {
      data = null;
    }
    if (r.statusCode >= 400) {
      final detail = data is Map ? data['detail'] : null;
      throw ApiError(r.statusCode, detail is String ? detail : 'Something went wrong (${r.statusCode}).');
    }
    return data;
  }

  /// Sign out: end this session and start again as a new guest.
  Future<void> signOut() async {
    try {
      await _send('POST', '/api/app/logout', {});
    } catch (_) {}
    await store.clear();
    _token = null;
    await refreshMe();
  }

  /// Delete the player and everything of theirs, then start again as a new guest.
  Future<void> deleteAccount() async {
    await _ensureToken();
    await _send('POST', '/api/app/delete-account', {});
    await store.clear();
    _token = null;
    await refreshMe();
  }
}
