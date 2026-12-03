import 'package:flutter/material.dart';

import 'priority_badge.dart';

/// Patient: optional confirmation. Help never waits for it, and not answering changes nothing.
class ConfirmCard extends StatelessWidget {
  final Map<String, dynamic> verification;
  final Future<void> Function(String answer) onAnswer;
  const ConfirmCard({super.key, required this.verification, required this.onAnswer});

  @override
  Widget build(BuildContext context) {
    final answer = (verification['confirmation'] ?? '').toString();
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Text('Your request is saved and the team is alerted.', style: TextStyle(fontWeight: FontWeight.w700)),
          Text(switch (answer) {
            'confirmed' => 'You confirmed that you need help.',
            'unable' => 'The team knows that the patient cannot answer.',
            _ => 'If you can, tell us you need help. Help does not wait for your answer.',
          }),
          if (answer != 'confirmed') ...[
            const SizedBox(height: 8),
            FilledButton(
                style: FilledButton.styleFrom(backgroundColor: const Color(0xFFD92D20), minimumSize: const Size.fromHeight(52)),
                onPressed: () => onAnswer('confirmed'), child: const Text('I need help')),
            if (answer != 'unable')
              TextButton(onPressed: () => onAnswer('unable'), child: const Text('The patient cannot answer')),
          ],
        ]),
      ),
    );
  }
}

/// Staff: what is known, what is missing, and (separately) what an AI wrote.
class StaffVerificationCard extends StatelessWidget {
  final Map<String, dynamic> verification;
  const StaffVerificationCard({super.key, required this.verification});

  static List<String> questions(Map<String, dynamic> v) => List<String>.from((v['result'] ?? {})['questions'] ?? const []);

  @override
  Widget build(BuildContext context) {
    final r = Map<String, dynamic>.from(verification['result'] ?? const {});
    final evidence = List<Map<String, dynamic>>.from(((r['evidence'] ?? []) as List).map((e) => Map<String, dynamic>.from(e)));
    final priority = Map<String, dynamic>.from(r['priority'] ?? const {});
    final ai = Map<String, dynamic>.from(verification['ai'] ?? const {});
    Widget group(String state, String title, IconData icon, Color color) {
      final items = evidence.where((e) => e['state'] == state);
      if (items.isEmpty) return const SizedBox.shrink();
      return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const SizedBox(height: 8),
        Row(children: [Icon(icon, size: 16, color: color), const SizedBox(width: 4), Text(title, style: const TextStyle(fontWeight: FontWeight.w700))]),
        for (final e in items) Text('• ${e['source']}: ${e['text']} ${e['note']}', style: const TextStyle(fontSize: 13)),
      ]);
    }

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text((verification['status_display'] ?? '').toString(), style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
          if (verification['status'] == 'failed') const Text('Please review the request yourself.'),
          if (r.isNotEmpty) ...[
            Text('What to do: ${r['next_action']}'),
            const SizedBox(height: 4),
            Row(children: [const Text('Assessed priority: '), PriorityBadge((priority['level'] ?? 'undetermined').toString())]),
            Text(((priority['why'] ?? []) as List).join(', '), style: const TextStyle(fontSize: 13)),
            Text('Patient: ${verification['confirmation_display']}'),
          ],
          group('verified', 'Verified', Icons.check_circle, Colors.green),
          group('unverified', 'Not verified', Icons.help, Colors.blue),
          group('inconsistent', 'Does not match', Icons.warning, Colors.red),
          group('missing', 'Missing', Icons.remove_circle_outline, Colors.grey),
          if (((r['suspicious'] ?? []) as List).isNotEmpty) ...[
            const SizedBox(height: 8),
            const Text('Unusual pattern. This is not proof of a false request.', style: TextStyle(fontWeight: FontWeight.w700)),
            for (final s in r['suspicious'] as List) Text('• $s', style: const TextStyle(fontSize: 13)),
          ],
          if (ai['text'] != null) ...[
            const Divider(),
            const Text('Summary written by AI - not evidence', style: TextStyle(fontWeight: FontWeight.w700)),
            Text(ai['text'].toString(), style: const TextStyle(fontSize: 13)),
          ],
        ]),
      ),
    );
  }
}
