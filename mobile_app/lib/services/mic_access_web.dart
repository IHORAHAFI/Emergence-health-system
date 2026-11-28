import 'dart:js_interop';
import 'dart:js_interop_unsafe'; // hasProperty (Dart SDK, no extra package)

import 'package:web/web.dart' as web;

import 'mic_access.dart';

const bool micIsWeb = true;

bool _granted = false; // asked once and allowed in this page session: do not ask again

/// Must be called from the microphone button's tap handler (user gesture).
Future<MicStatus> prepareMicrophone() async {
  final w = web.window;
  if (!w.isSecureContext) return MicStatus.insecure; // browsers only allow the microphone over HTTPS / localhost
  final speech = w.hasProperty('SpeechRecognition'.toJS).toDart || w.hasProperty('webkitSpeechRecognition'.toJS).toDart;
  if (!speech) return MicStatus.unsupported;
  if (!w.navigator.hasProperty('mediaDevices'.toJS).toDart) return MicStatus.unavailable;
  if (_granted) return MicStatus.ready;
  // Permission state, where the browser supports the query (Chrome does). "denied" cannot be re-asked by a site.
  try {
    final descriptor = {'name': 'microphone'}.jsify()! as JSObject;
    final state = await w.navigator.permissions.query(descriptor).toDart;
    if (state.state == 'denied') return MicStatus.denied;
    if (state.state == 'granted') {
      _granted = true;
      return MicStatus.ready;
    }
  } catch (_) {
    // query not supported for "microphone" (e.g. some Firefox / Safari versions): fall through to getUserMedia
  }
  try {
    final stream = await w.navigator.mediaDevices.getUserMedia(web.MediaStreamConstraints(audio: true.toJS)).toDart;
    for (final track in stream.getTracks().toDart) {
      track.stop(); // release at once - speech recognition opens the microphone itself
    }
    _granted = true;
    return MicStatus.ready;
  } catch (e) {
    return _fromDomError(e);
  }
}

MicStatus _fromDomError(Object e) {
  var name = '';
  try {
    name = (e as web.DOMException).name;
  } catch (_) {
    name = e.toString();
  }
  if (name.contains('NotAllowed') || name.contains('Security') || name.contains('Permission')) {
    return MicStatus.denied; // also what Chrome reports when Android blocked the prompt because of an overlay
  }
  if (name.contains('NotFound') || name.contains('Overconstrained')) return MicStatus.unavailable;
  if (name.contains('NotReadable') || name.contains('Abort')) return MicStatus.busy; // used by another app
  return MicStatus.other;
}
