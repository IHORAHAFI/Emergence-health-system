import 'package:flutter_test/flutter_test.dart';
import 'package:smart_emergency/services/voice_service.dart';

/// Every speech error, from the browser (Web Speech API) and from Android, must give the user its real reason -
/// never the generic "did not hear anything".
void main() {
  test('browser (Web Speech API) error codes', () {
    expect(VoiceService.issueFromError('not-allowed'), MicStatus.denied);
    expect(VoiceService.issueFromError('service-not-allowed'), MicStatus.denied);
    expect(VoiceService.issueFromError('no-speech'), MicStatus.noSpeech);
    expect(VoiceService.issueFromError('network'), MicStatus.network);
    expect(VoiceService.issueFromError('audio-capture'), MicStatus.unavailable);
    expect(VoiceService.issueFromError('speech_not_supported'), MicStatus.unsupported);
  });

  test('Android error codes', () {
    expect(VoiceService.issueFromError('error_insufficient_permissions'), MicStatus.denied);
    expect(VoiceService.issueFromError('error_permission'), MicStatus.denied);
    expect(VoiceService.issueFromError('error_no_match'), MicStatus.noSpeech);
    expect(VoiceService.issueFromError('error_speech_timeout'), MicStatus.noSpeech);
    expect(VoiceService.issueFromError('error_network_timeout'), MicStatus.network);
    expect(VoiceService.issueFromError('error_server'), MicStatus.network);
    expect(VoiceService.issueFromError('error_audio'), MicStatus.unavailable);
    expect(VoiceService.issueFromError('error_busy'), MicStatus.busy);
  });

  test('messages match the agreed wording', () {
    expect(VoiceService.messageFor(MicStatus.ready), 'Microphone ready. Please speak.');
    expect(VoiceService.messageFor(MicStatus.denied),
        'Microphone access is blocked. Allow microphone access in your browser settings.');
    expect(VoiceService.messageFor(MicStatus.unavailable),
        'Your browser cannot access the microphone. Try updating Chrome.');
    expect(VoiceService.messageFor(MicStatus.noSpeech), 'I did not hear anything. Please speak again.');
    expect(VoiceService.messageFor(MicStatus.network), 'Speech recognition failed because of a network problem.');
    expect(VoiceService.messageFor(MicStatus.unsupported), 'Your browser does not support this voice feature.');
  });

  test('only silence is reported as "did not hear anything"', () {
    for (final s in MicStatus.values.where((s) => s != MicStatus.noSpeech)) {
      expect(VoiceService.messageFor(s), isNot(contains('did not hear')));
    }
  });
}
