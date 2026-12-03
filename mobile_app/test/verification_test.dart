import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';
import 'package:smart_emergency/screens/emergency_request_screen.dart';
import 'package:smart_emergency/widgets/verification_card.dart';

Widget wrap(Widget w) => MaterialApp(home: Scaffold(body: SingleChildScrollView(child: w)));

void main() {
  test('request without GPS sends no position', () {
    final f = locationFields(null);
    expect(f['location_source'], 'none');
    expect(f.containsKey('latitude'), isFalse);
  });

  test('request with GPS sends the position', () {
    final f = locationFields(Position(latitude: -1.9, longitude: 30, timestamp: DateTime(2026), accuracy: 9, altitude: 0,
        altitudeAccuracy: 0, heading: 0, headingAccuracy: 0, speed: 0, speedAccuracy: 0));
    expect([f['latitude'], f['location_source'], f['location_consent']], [-1.9, 'gps', true]);
  });

  testWidgets('send button works without a location', (t) async {
    t.view.physicalSize = const Size(900, 4000);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    await t.pumpWidget(const MaterialApp(home: EmergencyRequestScreen()));
    final send = find.ancestor(of: find.text('SEND EMERGENCY REQUEST'), matching: find.bySubtype<FilledButton>());
    expect(t.widget<FilledButton>(send).onPressed, isNotNull);
  });

  testWidgets('patient can confirm', (t) async {
    final answers = <String>[];
    await t.pumpWidget(wrap(ConfirmCard(verification: const {}, onAnswer: (a) async => answers.add(a))));
    await t.tap(find.text('I need help'));
    await t.tap(find.text('The patient cannot answer'));
    expect(answers, ['confirmed', 'unable']);
  });

  testWidgets('after confirming there is nothing left to press', (t) async {
    await t.pumpWidget(wrap(ConfirmCard(verification: const {'confirmation': 'confirmed'}, onAnswer: (_) async {})));
    expect(find.text('I need help'), findsNothing);
  });

  testWidgets('staff card keeps AI text apart from evidence', (t) async {
    await t.pumpWidget(wrap(const StaffVerificationCard(verification: {
      'status': 'needs_review', 'status_display': 'Needs operator review', 'confirmation_display': 'No answer yet',
      'result': {
        'next_action': 'Call', 'priority': {'level': 'undetermined', 'why': ['x']},
        'suspicious': ['5 requests'], 'questions': ['Where?'],
        'evidence': [{'source': 'Location', 'state': 'missing', 'text': 'No location.', 'note': ''}],
      },
      'ai': {'text': 'Reported: pain'},
    })));
    expect(find.text('UNDETERMINED'), findsOneWidget);
    expect(find.textContaining('not proof'), findsOneWidget);
    expect(find.text('Summary written by AI - not evidence'), findsOneWidget);
  });

  testWidgets('staff card before the first result', (t) async {
    await t.pumpWidget(wrap(const StaffVerificationCard(verification: {'status': 'received', 'status_display': 'Received'})));
    expect(find.text('Received'), findsOneWidget);
  });
}
