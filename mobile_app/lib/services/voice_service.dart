import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_recognition_result.dart';
import 'package:speech_to_text/speech_to_text.dart';

import 'mic_access.dart';
import 'prefs_service.dart';

export 'mic_access.dart' show MicStatus;

/// Text-to-Speech + Speech-to-Text with the patient's language and speed.
///
/// Privacy: audio is never recorded or uploaded by this app. Recognition uses the phone's speech service;
/// on-device recognition is tried first and the platform service (which may use the network) is the fallback.
/// Only the recognised TEXT is sent to the backend, and only when the patient asks a question or answers.
class VoiceService {
  VoiceService._();
  static final instance = VoiceService._();

  final _tts = FlutterTts();
  final _stt = SpeechToText();
  bool _sttReady = false, _onDeviceFailed = false;
  final listening = ValueNotifier<bool>(false);
  String? lastError;

  static const _locales = {'en': 'en-US', 'fr': 'fr-FR', 'rw': 'rw-RW'};

  AppPrefs get _p => PrefsService.instance.p;

  Future<void> _configureTts() async {
    var lang = _locales[_p.language] ?? 'en-US';
    try {
      if (await _tts.isLanguageAvailable(lang) != true) lang = 'en-US'; // e.g. no Kinyarwanda voice installed
      await _tts.setLanguage(lang);
      await _tts.setSpeechRate(_p.voiceRate);
      await _tts.awaitSpeakCompletion(true);
    } catch (_) {}
  }

  /// Speaks [text] slowly and clearly (waits until finished). Does nothing if spoken responses are off,
  /// unless [force] (e.g. an emergency confirmation, which must always be heard).
  Future<void> say(String text, {bool force = false}) async {
    if (text.trim().isEmpty || (!_p.spokenResponses && !force)) return;
    await _configureTts();
    try {
      await _tts.stop();
      await _tts.speak(text.replaceAll(RegExp(r'\[\d+\]'), ''));
    } catch (_) {}
  }

  Future<void> stopSpeaking() async {
    try {
      await _tts.stop();
    } catch (_) {}
  }

  /// Pause speech where the platform supports it (Android 8+ / iOS); otherwise stops (replay starts again).
  Future<void> pauseSpeaking() async {
    try {
      final r = await _tts.pause();
      if (r != 1) await _tts.stop();
    } catch (_) {
      await stopSpeaking();
    }
  }

  /// Confidence of the last final recognition (0..1), or null when the speech service does not report one.
  double? lastConfidence;
  static const minConfidence = 0.5;

  /// Why the last microphone attempt did not produce words (or [MicStatus.ready]).
  MicStatus lastIssue = MicStatus.ready;
  Completer<String>? _session; // the running listenOnce, so an error can end it at once

  /// Maps speech errors from the browser (Web Speech API) and from Android / iOS to one reason.
  static MicStatus issueFromError(String code) {
    final c = code.toLowerCase();
    if (c.contains('not-allowed') || c.contains('service-not-allowed') || c.contains('permission')) {
      return MicStatus.denied;
    }
    if (c.contains('no-speech') || c.contains('no_match') || c.contains('speech_timeout')) return MicStatus.noSpeech;
    if (c.contains('network') || c.contains('server')) return MicStatus.network;
    if (c.contains('audio-capture') || c.contains('error_audio')) return MicStatus.unavailable;
    if (c.contains('busy')) return MicStatus.busy;
    if (c.contains('not supported') || c.contains('not_supported')) return MicStatus.unsupported;
    return MicStatus.other;
  }

  /// Message for the user. Never pretends an error was "silence".
  static String messageFor(MicStatus s) => switch (s) {
        MicStatus.ready => 'Microphone ready. Please speak.',
        MicStatus.denied => 'Microphone access is blocked. Allow microphone access in your browser settings.',
        MicStatus.unavailable => 'Your browser cannot access the microphone. Try updating Chrome.',
        MicStatus.unsupported => 'Your browser does not support this voice feature.',
        MicStatus.insecure => 'The microphone only works on a secure (https) page.',
        MicStatus.busy => 'The microphone is being used by another app. Close it and try again.',
        MicStatus.noSpeech => 'I did not hear anything. Please speak again.',
        MicStatus.network => 'Speech recognition failed because of a network problem.',
        MicStatus.other => 'Speech recognition stopped unexpectedly. Please try again.',
      };

  /// Run from the microphone button's tap: checks support and permission (asks once on the web) before listening.
  Future<MicStatus> prepare() async {
    if (_session != null || listening.value) return lastIssue = MicStatus.busy; // one session at a time
    final web = await prepareMicrophone();
    if (web != MicStatus.ready) return lastIssue = web;
    if (!await ensureStt()) {
      final why = issueFromError(lastError ?? '');
      return lastIssue = why == MicStatus.other ? MicStatus.unsupported : why;
    }
    return lastIssue = MicStatus.ready;
  }

  Future<bool> ensureStt() async {
    if (_sttReady) return true;
    try {
      _sttReady = await _stt.initialize(onError: (e) {
        lastError = e.errorMsg;
        if (e.errorMsg.contains('language') || e.errorMsg.contains('network') || e.errorMsg.contains('11')) {
          _onDeviceFailed = true;
        }
        listening.value = false;
        final issue = issueFromError(e.errorMsg);
        // "aborted" happens when we stop listening ourselves; anything else ends the session with its real reason
        if (!e.errorMsg.contains('aborted') && _session != null && !_session!.isCompleted) {
          lastIssue = issue;
          _session!.complete('');
        }
      }, onStatus: (s) => listening.value = s == 'listening');
    } catch (e) {
      lastError = '$e';
      _sttReady = false;
    }
    return _sttReady;
  }

  String? _sttLocale() => _locales[_p.language];

  /// Listens once. [onPartial] gets words as they are recognised, so callers can react to an emergency phrase
  /// before the sentence is finished. Returns the final text ('' if nothing / not available).
  Future<String> listenOnce({void Function(String partial)? onPartial, Duration max = const Duration(seconds: 12),
      bool preferOnDevice = true}) async {
    if (_session != null) {
      lastIssue = MicStatus.busy; // a second tap while listening never opens a second session
      return '';
    }
    if (!await ensureStt()) {
      lastIssue = MicStatus.unsupported;
      return '';
    }
    await stopSpeaking();
    final done = Completer<String>();
    _session = done;
    lastIssue = MicStatus.ready;
    var latest = '';
    lastConfidence = null;
    Future<void> start(bool onDevice) => _stt.listen(
          onResult: (SpeechRecognitionResult r) {
            latest = r.recognizedWords;
            onPartial?.call(latest);
            if (r.finalResult) lastConfidence = r.hasConfidenceRating ? r.confidence : null;
            if (r.finalResult && !done.isCompleted) done.complete(latest);
          },
          listenOptions: SpeechListenOptions(
            partialResults: true,
            onDevice: onDevice,
            listenFor: max,
            pauseFor: const Duration(seconds: 3),
            localeId: _sttLocale(),
            cancelOnError: true,
          ),
        );
    try {
      await start(preferOnDevice && !_onDeviceFailed);
    } catch (_) {
      _onDeviceFailed = true;
      try {
        await start(false);
      } catch (e) {
        lastError = '$e';
        lastIssue = issueFromError(lastError!);
        _session = null;
        return '';
      }
    }
    listening.value = true;
    final result = await done.future.timeout(max + const Duration(seconds: 2), onTimeout: () => latest);
    await stop(); // ends recognition: the browser / phone releases the microphone
    _session = null;
    if (result.trim().isEmpty && lastIssue == MicStatus.ready) lastIssue = MicStatus.noSpeech;
    return result;
  }

  Future<void> stop() async {
    try {
      await _stt.stop();
    } catch (_) {}
    listening.value = false;
  }
}

/// What the patient meant. Simple keyword rules (English + French), deliberately conservative:
/// emergency words always win, and an unclear answer is treated as "not understood", never as "I'm fine".
class VoiceIntent {
  final String kind; // emergency | yes | no | help | repeat | test | results | contact | question | unknown
  final String? testCode;
  final List<String> symptoms;
  const VoiceIntent(this.kind, {this.testCode, this.symptoms = const []});
}

class VoiceIntents {
  static const _emergency = [
    'emergency', 'help me', 'call an ambulance', 'ambulance', "can't breathe", 'cannot breathe', 'not breathing',
    'chest pain', 'heart attack', 'stroke', 'bleeding', 'unconscious', 'i fell', 'fallen', 'seizure',
    'call emergency', 'medical assistance', 'urgence', 'au secours', 'aidez-moi', 'je ne peux pas respirer',
    'douleur thoracique',
    // Kinyarwanda recognition words (input only, never used to write replies) - to be checked by a native speaker
    'mfasha', 'ubutabazi',
  ];
  static const _symptomWords = {
    'chest pain': 'chest_pain', 'douleur thoracique': 'chest_pain', "can't breathe": 'cannot_breathe',
    'cannot breathe': 'cannot_breathe', 'hard to breathe': 'cannot_breathe', 'short of breath': 'cannot_breathe',
    'difficulty breathing': 'cannot_breathe', 'trouble breathing': 'cannot_breathe', 'du mal à respirer': 'cannot_breathe',
    'dizzy': 'dizzy', 'vertige': 'dizzy', 'weak': 'weak', 'faible': 'weak', 'fever': 'fever', 'fièvre': 'fever',
    'pain': 'pain', 'hurt': 'pain', 'douleur': 'pain', 'bleeding': 'severe_bleeding', 'fell': 'cannot_move',
    "can't move": 'cannot_move', 'vomit': 'nausea',
  };
  static const _yes = ['yes', 'yeah', 'yep', 'i am okay', "i'm okay", 'i am ok', "i'm ok", 'fine', 'i am fine',
    "i'm fine", 'good', 'oui', 'ça va', 'ca va', 'yego', 'ndi muzima'];
  static const _no = ['no', 'not okay', 'not ok', 'not good', 'not fine', 'bad', 'non', 'pas bien', 'oya'];
  static const _tests = {
    'heart rate': 'heart_rate', 'pulse': 'heart_rate', 'temperature': 'temperature', 'oxygen': 'spo2',
    'blood pressure': 'blood_pressure', 'breathing rate': 'respiratory', 'all vital': 'all', 'vital signs': 'all',
  };

  static List<String> symptoms(String t) {
    final q = t.toLowerCase();
    return {for (final e in _symptomWords.entries) if (q.contains(e.key)) e.value}.toList();
  }

  static bool isEmergency(String t) {
    final q = t.toLowerCase();
    return _emergency.any(q.contains);
  }

  static VoiceIntent parse(String text) {
    final q = ' ${text.toLowerCase().trim()} ';
    if (q.trim().isEmpty) return const VoiceIntent('unknown');
    if (isEmergency(q)) return VoiceIntent('emergency', symptoms: symptoms(q));
    if (RegExp(r'\b(repeat|again|say that again|what did you say|répète|repete)\b').hasMatch(q)) {
      return const VoiceIntent('repeat');
    }
    if (RegExp(r'\b(doctor|nurse|talk to (a |someone)|médecin|docteur)\b').hasMatch(q)) return const VoiceIntent('contact');
    if (RegExp(r'\b(test|check|measure|mesurer)\b').hasMatch(q)) {
      for (final e in _tests.entries) {
        if (q.contains(e.key)) return VoiceIntent('test', testCode: e.value);
      }
      return const VoiceIntent('test');
    }
    if (RegExp(r'\b(result|results|résultat|readings)\b').hasMatch(q)) return const VoiceIntent('results');
    final no = _no.any((w) => RegExp('\\b${RegExp.escape(w)}\\b').hasMatch(q));
    final yes = _yes.any((w) => RegExp('\\b${RegExp.escape(w)}\\b').hasMatch(q));
    if (no) return VoiceIntent('no', symptoms: symptoms(q)); // "no, not okay" beats an accidental "okay"
    if (yes) return const VoiceIntent('yes');
    if (symptoms(q).isNotEmpty) return VoiceIntent('no', symptoms: symptoms(q));
    return const VoiceIntent('question');
  }
}

@visibleForTesting
VoiceIntent parseForTest(String t) => VoiceIntents.parse(t);
