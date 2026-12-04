import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';

import '../services/voice_service.dart';
import '../theme.dart';

/// The answer chosen on the board.
class BoardAnswer {
  final String answer; // ok | not_ok
  const BoardAnswer(this.answer);
}

/// YES / NO answer to a check-in question. Calls [onAnswer] when the patient taps.
class CommunicationBoard extends StatefulWidget {
  final void Function(BoardAnswer a) onAnswer;
  final String question;
  const CommunicationBoard({super.key, required this.onAnswer, this.question = 'Are you okay?'});
  @override
  State<CommunicationBoard> createState() => _CommunicationBoardState();
}

class _CommunicationBoardState extends State<CommunicationBoard> {
  void _speak(String t) {
    VoiceService.instance.say(t, force: true);
    SemanticsService.announce(t, TextDirection.ltr);
  }

  void _send(String answer) => widget.onAnswer(BoardAnswer(answer));

  Widget _big(String label, String speech, IconData icon, Color color, VoidCallback onTap) => Expanded(
        child: Semantics(
          button: true,
          label: speech,
          child: Material(
            color: color,
            borderRadius: BorderRadius.circular(24),
            child: InkWell(
              borderRadius: BorderRadius.circular(24),
              onTap: () {
                _speak(speech);
                onTap();
              },
              // the visible word is hidden from screen readers: the Semantics label above says it once
              child: ExcludeSemantics(
                child: SizedBox(
                  height: 120,
                  child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                    Icon(icon, color: Colors.white, size: 48),
                    Text(label, style: const TextStyle(color: Colors.white, fontSize: 22, fontWeight: FontWeight.w900)),
                  ]),
                ),
              ),
            ),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        _big('YES', "Yes, I'm okay", Icons.thumb_up, AppColors.ok, () => _send('ok')),
        const SizedBox(width: 10),
        _big('NO', "No, I'm not okay", Icons.thumb_down, AppColors.warn, () => _send('not_ok')),
      ]),
    ]);
  }
}
