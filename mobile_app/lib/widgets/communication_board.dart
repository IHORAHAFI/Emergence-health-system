import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';

import '../services/voice_service.dart';
import '../theme.dart';

/// What the patient chose on the board.
class BoardAnswer {
  final String answer; // ok | not_ok | help
  final List<String> symptoms;
  final int? pain;
  final String? painArea;
  const BoardAnswer(this.answer, {this.symptoms = const [], this.pain, this.painArea});
}

/// Emergency cards only (keys understood by the backend). Icons + very short words for people who cannot read
/// well; every card is read aloud when chosen and has a screen-reader label.
const symptomCards = <(String, String, IconData, Color)>[
  ('cannot_breathe', "I can't breathe properly", Icons.air, AppColors.emergency),
  ('emergency_help', 'I need emergency help', Icons.emergency, AppColors.emergency),
];

/// YES / NO / HELP + emergency cards. Calls [onAnswer] when the patient confirms.
class CommunicationBoard extends StatefulWidget {
  final void Function(BoardAnswer a) onAnswer;
  final String question;
  const CommunicationBoard({super.key, required this.onAnswer, this.question = 'Are you okay?'});
  @override
  State<CommunicationBoard> createState() => _CommunicationBoardState();
}

class _CommunicationBoardState extends State<CommunicationBoard> {
  final _chosen = <String>{};
  bool _details = false;

  void _speak(String t) {
    VoiceService.instance.say(t, force: true);
    SemanticsService.announce(t, TextDirection.ltr);
  }

  void _send(String answer) {
    final severe = _chosen.contains('emergency_help') || _chosen.contains('cannot_breathe');
    widget.onAnswer(BoardAnswer(severe ? 'help' : answer, symptoms: _chosen.toList()));
  }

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
        _big('NO', "No, I'm not okay", Icons.thumb_down, AppColors.warn, () => setState(() => _details = true)),
      ]),
      const SizedBox(height: 10),
      Row(children: [
        _big('HELP', 'I need help now', Icons.emergency, AppColors.emergency, () {
          _chosen.add('emergency_help');
          _send('help');
        }),
      ]),
      if (_details) ...[
        const SizedBox(height: 16),
        const Text('Tap what is wrong', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
        const SizedBox(height: 8),
        GridView.count(
          crossAxisCount: 2,
          shrinkWrap: true,
          physics: const NeverScrollableScrollPhysics(),
          mainAxisSpacing: 8,
          crossAxisSpacing: 8,
          childAspectRatio: 1.6,
          children: [
            for (final c in symptomCards)
              Semantics(
                button: true,
                selected: _chosen.contains(c.$1),
                label: c.$2,
                child: Material(
                  color: _chosen.contains(c.$1) ? c.$4 : Colors.white,
                  borderRadius: BorderRadius.circular(18),
                  child: InkWell(
                    borderRadius: BorderRadius.circular(18),
                    onTap: () {
                      _speak(c.$2);
                      setState(() => _chosen.contains(c.$1) ? _chosen.remove(c.$1) : _chosen.add(c.$1));
                    },
                    child: ExcludeSemantics(child: Container(
                      decoration: BoxDecoration(borderRadius: BorderRadius.circular(18), border: Border.all(color: c.$4, width: 2)),
                      padding: const EdgeInsets.all(8),
                      child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                        Icon(c.$3, size: 34, color: _chosen.contains(c.$1) ? Colors.white : c.$4),
                        Text(c.$2, textAlign: TextAlign.center,
                            style: TextStyle(fontWeight: FontWeight.w700, color: _chosen.contains(c.$1) ? Colors.white : null)),
                      ]),
                    )),
                  ),
                ),
              ),
          ],
        ),
        const SizedBox(height: 16),
        FilledButton.icon(
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(64)),
          onPressed: () {
            _speak('Sending your answer');
            _send('not_ok');
          },
          icon: const Icon(Icons.send),
          label: const Text('Send', style: TextStyle(fontSize: 20)),
        ),
      ],
    ]);
  }

}
