import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

import 'bench.dart';
import 'fake_reply.dart';
import 'streaming_voice.dart';

void main() => runApp(const MaterialApp(home: TryPage()));

/// For trying by ear on a phone: play, interrupt, and run every measurement.
class TryPage extends StatefulWidget {
  const TryPage({super.key});

  @override
  State<TryPage> createState() => _TryPageState();
}

class _TryPageState extends State<TryPage> {
  late final Future<void> _ready = startEngine();
  final _log = <String>[];
  Sample _sample = Sample.pcm24k;
  Arrival _arrival = Arrival.steady;
  Joining _joining = Joining.streamPerSentence;
  int _prebufferMs = 300;
  StreamingVoice? _voice;
  bool _measuring = false;

  void _say(String line) {
    if (mounted) setState(() => _log.insert(0, line));
  }

  Future<void> _play() async {
    await _voice?.stop();
    final sentences = await _sample.sentences();
    final voice = StreamingVoice(
      format: _sample.format,
      joining: _joining,
      prebuffer: Duration(milliseconds: _prebufferMs),
      onSentence: (i) => _say('sentence ${i + 1}'),
      onStarved: () => _say('ran dry, waiting'),
    );
    setState(() => _voice = voice);
    unawaited(
      _arrival.deliver(
        voice,
        _sample,
        sentences,
        cancelled: () => _voice != voice,
      ),
    );
    await voice.done;
    if (mounted && _voice == voice) setState(() => _voice = null);
  }

  Future<void> _interrupt() async {
    final voice = _voice;
    setState(() => _voice = null);
    await voice?.stop();
    _say('interrupted');
  }

  Future<void> _measure() async {
    await _voice?.stop();
    setState(() => _measuring = true);
    for (final measure in measurements) {
      _say(jsonEncode(await measure()));
    }
    if (mounted) setState(() => _measuring = false);
  }

  Widget _choice<T>(
    T value,
    List<T> all,
    String Function(T) name,
    void Function(T) set,
  ) => DropdownButton<T>(
    value: value,
    items: [
      for (final v in all) DropdownMenuItem(value: v, child: Text(name(v))),
    ],
    onChanged: (v) => setState(() => set(v as T)),
  );

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Streaming voice')),
    body: FutureBuilder(
      future: _ready,
      builder: (context, engine) {
        if (engine.hasError) return Text('${engine.error}');
        if (engine.connectionState != ConnectionState.done) {
          return const Center(child: CircularProgressIndicator());
        }
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Wrap(
              spacing: 16,
              children: [
                _choice(
                  _sample,
                  Sample.values,
                  (v) => v.name,
                  (v) => _sample = v,
                ),
                _choice(
                  _arrival,
                  [Arrival.steady, Arrival.stalled, Arrival.lateSentence],
                  (v) => v.name,
                  (v) => _arrival = v,
                ),
                _choice(
                  _joining,
                  Joining.values,
                  (v) => v.name,
                  (v) => _joining = v,
                ),
                _choice(
                  _prebufferMs,
                  const [100, 200, 300, 500, 1000],
                  (v) => '$v ms',
                  (v) => _prebufferMs = v,
                ),
              ],
            ),
            Wrap(
              spacing: 8,
              children: [
                FilledButton(
                  onPressed: _measuring ? null : _play,
                  child: const Text('Play'),
                ),
                FilledButton.tonal(
                  onPressed: _voice == null ? null : _interrupt,
                  child: const Text('Interrupt'),
                ),
                OutlinedButton(
                  onPressed: _measuring ? null : _measure,
                  child: Text(_measuring ? 'Measuring…' : 'Measure all'),
                ),
              ],
            ),
            for (final line in _log) SelectableText(line),
          ],
        );
      },
    ),
  );
}
