import 'dart:async';

import 'package:flutter/material.dart';

import '../services/api_service.dart';
import '../services/ble_service.dart';
import '../services/voice_service.dart';
import '../theme.dart';
import '../widgets/common.dart';
import 'ble_connect_screen.dart';
import 'checkin_screen.dart';

/// Home monitoring: connect the patient's own Bluetooth device; every REAL measurement is sent to the server,
/// which checks it (age-specific limits + NEWS2) and starts a check-in or escalation if it is concerning.
class HomeMonitoringScreen extends StatefulWidget {
  const HomeMonitoringScreen({super.key});
  @override
  State<HomeMonitoringScreen> createState() => _HomeMonitoringScreenState();
}

class _HomeMonitoringScreenState extends State<HomeMonitoringScreen> {
  StreamSubscription<BleMeasurement>? _sub;
  String? _device, _last;
  final _log = <String>[];
  Map<String, dynamic>? _mine; // GET /devices/: consent, my devices, latest readings (from the server)

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d = Map<String, dynamic>.from(await ApiService.instance.get('/devices/'));
      if (mounted) setState(() => _mine = d);
    } catch (e) {
      if (mounted) toast(context, e, error: true);
    }
  }

  Future<void> _consent(bool on) async {
    try {
      on ? await ApiService.instance.post('/home-monitoring/consent/') : await ApiService.instance.delete('/home-monitoring/consent/');
      await _load();
    } catch (e) {
      if (mounted) toast(context, e, error: true);
    }
  }

  Future<void> _setDevice(Map d, bool connected) async {
    try {
      if (d['kind'] == 'usb') {
        await ApiService.instance.delete('/devices/usb/${Uri.encodeComponent(d['identifier'])}/');
      } else {
        await ApiService.instance.post('/devices/bluetooth/${d['id']}/', {'connected': connected});
        if (!connected) {
          await _sub?.cancel();
          await BleService.instance.disconnect();
          setState(() => _device = null);
        }
      }
      await _load();
    } catch (e) {
      if (mounted) toast(context, e, error: true);
    }
  }

  @override
  void dispose() {
    _sub?.cancel();
    BleService.instance.disconnect();
    super.dispose();
  }

  Future<void> _connect() async {
    final p = await Navigator.push<HealthProfile>(context, MaterialPageRoute(builder: (_) => const BleConnectScreen()));
    if (p == null || !mounted) return;
    final dev = BleService.instance.device;
    try { // the server must know the device before it accepts readings from it
      await ApiService.instance.post('/devices/bluetooth/', {'device': {
        'device_identifier': dev?.remoteId.str ?? '', 'kind': p.kind,
        'name': (dev == null || dev.platformName.isEmpty) ? p.label : dev.platformName}});
    } catch (e) {
      if (mounted) toast(context, e, error: true);
      return;
    }
    setState(() => _device = p.label);
    VoiceService.instance.say('${p.label} connected. Take a measurement.');
    _load();
    await _sub?.cancel();
    _sub = BleService.instance.measurements.listen((m) async {
      try {
        final r = Map<String, dynamic>.from(
            await ApiService.instance.post('/home-monitoring/readings/', {...m.values, 'device': m.device}));
        final text = m.values.entries.map((e) => '${e.key.split('_').first} ${e.value}').join(', ');
        setState(() {
          _last = 'Sent: $text';
          _log.insert(0, '${TimeOfDay.now().format(context)}  $text');
        });
        final ev = r['event'];
        _load();
        if (ev is Map && ev['status'] == 'awaiting_response' && mounted) {
          Navigator.push(context, MaterialPageRoute(builder: (_) => CheckInScreen(event: Map<String, dynamic>.from(ev))));
        } else {
          VoiceService.instance.say('Measurement received.');
        }
      } catch (e) {
        if (mounted) toast(context, e, error: true);
      }
    });
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Home monitoring')),
        body: ListView(padding: const EdgeInsets.all(16), children: [
          const Text('Readings from your own device are checked automatically. If something looks concerning, your '
              'assistant will ask how you feel, and the emergency team is told if you need help or do not answer.',
              style: TextStyle(fontSize: 15)),
          const SizedBox(height: 12),
          if (_mine != null)
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Share readings from my devices'),
              subtitle: Text(_mine!['consent'] == true ? 'On: readings are saved and checked' : 'Off: nothing is sent'),
              value: _mine!['consent'] == true,
              onChanged: _consent,
            ),
          const SizedBox(height: 8),
          if (_device == null)
            FilledButton.icon(onPressed: _connect, icon: const Icon(Icons.bluetooth), label: const Text('Connect device'))
          else
            Card(
              child: ListTile(
                leading: const Icon(Icons.bluetooth_connected, color: AppColors.ok),
                title: Text(_device!),
                subtitle: Text(_last ?? 'Take a measurement on the device'),
                trailing: const SourceBadge(simulated: false),
              ),
            ),
          const SizedBox(height: 16),
          for (final l in _log) Text(l, style: const TextStyle(color: Colors.black54)),
          if (_mine != null) ...[
            const SectionTitle('My devices'),
            if ((_mine!['devices'] as List).isEmpty) const Text('No devices yet.'),
            for (final d in (_mine!['devices'] as List).cast<Map>())
              Card(
                child: ListTile(
                  title: Text('${d['type']}: ${d['name']}'),
                  subtitle: Text([
                    d['state_display'],
                    if (d['latest'] != null)
                      (d['latest']['values'] as List).map((v) => '${v['label']} ${v['value']} ${v['unit']}').join(', '),
                    '${d['readings_sent']} readings sent',
                  ].join('\n')),
                  isThreeLine: true,
                  leading: SourceBadge(simulated: d['simulated'] == true),
                  trailing: TextButton(
                    onPressed: () => _setDevice(d, d['kind'] != 'usb' && d['connected'] != true),
                    child: Text(d['kind'] == 'usb' ? 'Remove' : d['connected'] == true ? 'Disconnect' : 'Reconnect'),
                  ),
                ),
              ),
          ],
        ]),
      );
}
