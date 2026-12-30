import 'dart:math';
import 'dart:typed_data';

import 'package:flutter/services.dart';

import 'streaming_voice.dart';

/// Length of each made-up sentence.
const sentenceLength = Duration(milliseconds: 1200);

/// A made-up reply: three tones, 440, 550 and 660 Hz (tool/make_tones.sh).
enum Sample {
  pcm24k(VoiceFormat.pcm24k, 48000),
  mp3At24k(VoiceFormat.mp3, 8000, 'mp3_24k'),
  mp3At44k(VoiceFormat.mp3, 16000, 'mp3_44k'),
  mp3Tagged(VoiceFormat.mp3, 16000, 'mp3_tagged');

  const Sample(this.format, this.bytesPerSecond, [this.asset]);

  final VoiceFormat format;
  final int bytesPerSecond;
  final String? asset;

  Future<List<Uint8List>> sentences() async => [
    for (var i = 0; i < 3; i++)
      if (asset == null)
        _tone(440.0 + 110 * i)
      else
        Uint8List.sublistView(await rootBundle.load('assets/${asset}_$i.mp3')),
  ];
}

Uint8List _tone(double hz) {
  final samples = Int16List(24000 * sentenceLength.inMilliseconds ~/ 1000);
  for (var i = 0; i < samples.length; i++) {
    samples[i] = (0.5 * 32767 * sin(2 * pi * hz * i / 24000)).round();
  }
  return samples.buffer.asUint8List();
}

/// How the made-up reply arrives: pieces of 100 ms of sound, [speed] times as fast as
/// they play, with a [stall] once 400 ms of sound have come, and a [pause] before the
/// second sentence. The figures are assumptions, not measurements of a provider.
class Arrival {
  const Arrival(
    this.name, {
    this.speed = 2,
    this.stall = Duration.zero,
    this.pause = Duration.zero,
  });

  static const steady = Arrival('steady');
  static const stalled = Arrival('stalled', stall: Duration(milliseconds: 400));
  static const lateSentence = Arrival(
    'lateSentence',
    pause: Duration(milliseconds: 1500),
  );

  final String name;
  final double speed;
  final Duration stall;
  final Duration pause;

  /// Gives [sentences] to [voice] at this pace, until [cancelled].
  Future<void> deliver(
    StreamingVoice voice,
    Sample sample,
    List<Uint8List> sentences, {
    void Function()? onFirst,
    bool Function()? cancelled,
  }) async {
    final clock = Stopwatch()..start();
    final step = Duration(microseconds: (100000 / speed).round());
    final size = sample.bytesPerSecond ~/ 10;
    var due = Duration.zero;
    for (final (i, sentence) in sentences.indexed) {
      if (i == 1) due += pause;
      for (var at = 0, n = 0; at < sentence.length; at += size, n++) {
        if (i == 0 && n == 4) due += stall;
        final wait = due - clock.elapsed;
        if (wait > Duration.zero) await Future<void>.delayed(wait);
        if (cancelled?.call() ?? false) return;
        if (i == 0 && n == 0) onFirst?.call();
        voice.add(
          Uint8List.sublistView(sentence, at, min(at + size, sentence.length)),
        );
        due += step;
      }
      voice.endSentence();
    }
    voice.finish();
  }
}
