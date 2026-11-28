import 'mic_access.dart';

/// Phone app: the speech_to_text plugin requests the Android / iOS microphone permission during initialisation.
Future<MicStatus> prepareMicrophone() async => MicStatus.ready;

const bool micIsWeb = false;
