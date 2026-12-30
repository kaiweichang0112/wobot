// The capture API is experimental in the version this Flutter can use.
// ignore_for_file: experimental_member_use

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_soloud/flutter_soloud.dart';

/// The rate the engine mixes at.
const engineRate = 48000;

/// A silence in what was played.
class Gap {
  const Gap(this.afterMs, this.lengthMs);

  /// Sound heard before it.
  final double afterMs;
  final double lengthMs;

  /// Whether it falls where one sentence ends and the next begins; else it is in the
  /// middle of a sentence, where it is heard as a stutter.
  bool atBoundary(double sentenceMs) {
    final off = afterMs % sentenceMs;
    return off < 80 || sentenceMs - off < 80;
  }

  @override
  String toString() =>
      '${lengthMs.toStringAsFixed(0)}@${afterMs.toStringAsFixed(0)}';
}

/// Records what the engine hands to the phone's output, sample by sample: the exact
/// sound, but not the delay of the hardware after it.
class Probe {
  final _chunks = <Float32List>[];
  StreamSubscription<Uint8List>? _sub;
  int _frames = 0;
  AudioSource? _hum;

  /// When the first sound reached the recording, by the clock.
  DateTime? firstHeard;

  /// Samples handed over so far. Read from Dart it lags by up to one mix block.
  int get frames => _frames;
  int get rate => engineRate;

  /// The engine stops the output device while nothing plays or all of it waits for data,
  /// and the recording then stands still. Unless [cold], a hum far below hearing keeps
  /// the device running, so that samples count time.
  Future<void> start({bool cold = false}) async {
    if (!cold) {
      final hum = Int16List(engineRate);
      for (var i = 0; i < hum.length; i++) {
        hum[i] = i.isEven ? 30 : -30; // about -60 dB
      }
      final source = _hum = SoLoud.instance.setBufferStream(
        maxBufferSizeDuration: const Duration(seconds: 2),
        bufferingTimeNeeds: 0.1,
        sampleRate: engineRate,
      );
      SoLoud.instance.addAudioDataStream(source, hum.buffer.asUint8List());
      SoLoud.instance.setDataIsEnded(source);
      SoLoud.instance.play(source, looping: true);
    }
    _sub = SoLoud.instance
        .startMixerOutputStream(notificationThresholdBytes: 1024)
        .listen((bytes) {
          final copy = Float32List.sublistView(Uint8List.fromList(bytes));
          if (firstHeard == null && firstSound(copy) >= 0) {
            firstHeard = DateTime.now();
          }
          _chunks.add(copy);
          _frames += copy.length;
        });
  }

  Future<Float32List> stop() async {
    SoLoud.instance.stopMixerOutputStream();
    await _sub?.cancel();
    final hum = _hum;
    if (hum != null) await SoLoud.instance.disposeSource(hum);
    final all = Float32List(_frames);
    var at = 0;
    for (final chunk in _chunks) {
      all.setAll(at, chunk);
      at += chunk.length;
    }
    return all;
  }
}

const _quiet = 0.02;

/// Index of the first sample heard from [from] on, or -1.
int firstSound(Float32List s, [int from = 0]) =>
    s.indexWhere((v) => v.abs() > _quiet, from);

int lastSound(Float32List s) => s.lastIndexWhere((v) => v.abs() > _quiet);

/// Silences of 3 ms or more between the first and the last sound.
List<Gap> gaps(Float32List s, int rate) {
  final found = <Gap>[];
  final first = firstSound(s);
  if (first < 0) return found;
  var heard = 0;
  var last = first;
  for (var i = first; i < s.length; i++) {
    if (s[i].abs() <= _quiet) continue;
    final silent = i - last - 1;
    if (silent >= rate * 3 ~/ 1000) {
      found.add(Gap(heard * 1000 / rate, silent * 1000 / rate));
    } else {
      heard += silent;
    }
    heard++;
    last = i;
  }
  return found;
}

/// Pitch of a stretch of a tone, from its zero crossings.
double pitch(Float32List s, int from, int length, int rate) {
  var up = 0;
  for (var i = from + 1; i < from + length && i < s.length; i++) {
    if (s[i - 1] < 0 && s[i] >= 0) up++;
  }
  return up * rate / length;
}
