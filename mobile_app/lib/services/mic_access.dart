/// Microphone access check, run when the user presses the microphone button (never automatically).
///
/// Web (Chrome on Android / desktop): checks HTTPS, Web Speech support and the microphone permission state; if the
/// state is not yet "granted" it asks once with getUserMedia({audio: true}) - inside the user's tap, as browsers
/// require - and immediately stops the returned tracks so the microphone is released before speech recognition
/// starts. A website can never grant itself permission: when the browser or Android blocks the prompt (for example
/// because another app draws an overlay on the screen), the user has to allow it in the settings.
/// Phone app (Android / iOS): the speech plugin asks for the RECORD_AUDIO permission itself, so this returns ready.
library;

export 'mic_access_stub.dart' if (dart.library.js_interop) 'mic_access_web.dart';

/// Why the microphone can or cannot be used, and why a listening attempt ended without words.
enum MicStatus { ready, denied, unavailable, unsupported, insecure, busy, noSpeech, network, other }
