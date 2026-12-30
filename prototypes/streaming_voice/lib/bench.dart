import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:audio_session/audio_session.dart';
import 'package:flutter_soloud/flutter_soloud.dart';
import 'package:just_audio/just_audio.dart' as just_audio;
import 'package:path_provider/path_provider.dart';

import 'fake_reply.dart';
import 'probe.dart';
import 'streaming_voice.dart';

/// Sets the phone up as the app does, and starts the engine.
Future<void> startEngine() async {
  if (Platform.isIOS || Platform.isAndroid) {
    final session = await AudioSession.instance;
    await session.configure(const AudioSessionConfiguration.speech());
    await session.setActive(true);
  }
  await SoLoud.instance.init(
    sampleRate: engineRate,
    bufferSize: 1024,
    channels: Channels.mono,
  );
}

typedef Row = Map<String, Object?>;

/// One reply played to its end, and what was heard of it.
Future<Row> measureReply(
  Sample sample,
  Arrival arrival,
  Duration prebuffer, [
  Joining joining = Joining.streamPerSentence,
]) async {
  final sentences = await sample.sentences();
  final probe = Probe();
  await probe.start();
  await Future<void>.delayed(const Duration(milliseconds: 200));
  var starved = 0;
  final started = <int>[];
  final voice = StreamingVoice(
    format: sample.format,
    joining: joining,
    prebuffer: prebuffer,
    onSentence: started.add,
    onStarved: () => starved++,
  );
  var firstByte = 0;
  await arrival.deliver(
    voice,
    sample,
    sentences,
    onFirst: () => firstByte = probe.frames,
  );
  var timedOut = false;
  await voice.done.timeout(
    const Duration(seconds: 8),
    onTimeout: () => timedOut = true,
  );
  await Future<void>.delayed(const Duration(milliseconds: 150));
  final heard = await probe.stop();
  final rate = probe.rate;
  final all = gaps(heard, rate);
  final first = firstSound(heard);
  final total = first < 0 ? 0.0 : (lastSound(heard) - first + 1) * 1000 / rate;
  final silent = all.fold(0.0, (sum, g) => sum + g.lengthMs);
  final sentenceMs = sentenceLength.inMilliseconds.toDouble();
  List<int> lengths(bool boundary) => [
    for (final g in all)
      if (g.atBoundary(sentenceMs) == boundary) g.lengthMs.round(),
  ];
  return {
    'test': 'reply',
    'sample': sample.name,
    'arrival': arrival.name,
    'joining': joining.name,
    'prebufferMs': prebuffer.inMilliseconds,
    'firstSoundMs': first < 0
        ? null
        : ((first - firstByte) * 1000 / rate).round(),
    'betweenSentencesMs': lengths(true),
    'midSentenceMs': lengths(false),
    'heardMs': (total - silent).round(),
    'starved': starved,
    'sentences': started.length,
    if (timedOut) 'timedOut': true,
  };
}

/// The first sound of a reply when the output device has been standing still, as it is
/// after a silence: by the clock, so with the time the device takes to start.
Future<Row> measureColdStart(Sample sample) async {
  final sentences = await sample.sentences();
  await Future<void>.delayed(const Duration(milliseconds: 700));
  final probe = Probe();
  await probe.start(cold: true);
  final voice = StreamingVoice(format: sample.format);
  final clock = DateTime.now();
  // All at once, so that only the player's own time is left.
  voice.add(sentences.first);
  voice.finish();
  await voice.done;
  await probe.stop();
  return {
    'test': 'coldStart',
    'sample': sample.name,
    'firstSoundMs': probe.firstHeard?.difference(clock).inMilliseconds,
  };
}

/// A reply interrupted at [after] from its first bytes, while more keeps arriving,
/// and another one straight after it.
Future<Row> measureInterruption(Sample sample, Duration after) async {
  final sentences = await sample.sentences();
  final probe = Probe();
  await probe.start();
  await Future<void>.delayed(const Duration(milliseconds: 200));
  final voice = StreamingVoice(format: sample.format);
  final delivery = Arrival.steady.deliver(voice, sample, sentences);
  await Future<void>.delayed(after);
  final asked = probe.frames;
  final stopping = voice.stop();
  final call = Stopwatch()..start();
  await stopping;
  call.stop();
  // What was still on its way is given to the stopped reply, and must not be heard.
  await delivery;
  await Future<void>.delayed(const Duration(milliseconds: 100));
  final quiet = probe.frames;

  final next = StreamingVoice(format: sample.format);
  await Arrival.steady.deliver(next, sample, [sentences[2]]);
  await next.done;
  await Future<void>.delayed(const Duration(milliseconds: 100));
  final heard = await probe.stop();
  final rate = probe.rate;
  final last = lastSound(Float32List.sublistView(heard, 0, quiet));
  final again = firstSound(heard, quiet);
  return {
    'test': 'interruption',
    'sample': sample.name,
    'afterMs': after.inMilliseconds,
    // Null when it was still filling its buffer: nothing had been heard.
    'silentAfterMs': last < 0 ? null : ((last - asked) * 1000 / rate).round(),
    'stopCallMs': call.elapsedMilliseconds,
    'nextReplyHz': again < 0
        ? null
        : pitch(heard, again + rate ~/ 10, rate ~/ 2, rate).round(),
  };
}

/// The app's way today: whole files, one after another through just_audio. Its sound
/// cannot be recorded, so the time beyond the sound itself is what is measured.
Future<Row> measureFiles(Sample sample) async {
  final sentences = await sample.sentences();
  final dir = await getTemporaryDirectory();
  final player = just_audio.AudioPlayer();
  final extra = <int>[];
  for (var round = 0; round < 2; round++) {
    for (final (i, sentence) in sentences.indexed) {
      final clock = Stopwatch()..start();
      final file = File('${dir.path}/speech-${i % 2}.mp3');
      await file.writeAsBytes(sentence, flush: true);
      final length = await player.setFilePath(file.path);
      await player.play();
      await player.pause();
      extra.add(clock.elapsedMilliseconds - (length?.inMilliseconds ?? 0));
    }
  }
  await player.dispose();
  return {'test': 'files', 'sample': sample.name, 'extraMs': extra};
}

const _ms100 = Duration(milliseconds: 100);
const _ms300 = Duration(milliseconds: 300);
const _ms500 = Duration(milliseconds: 500);

/// Every measurement, in the order they run.
List<Future<Row> Function()> get measurements => [
  for (final sample in Sample.values) ...[
    for (final prebuffer in [_ms100, _ms300])
      () => measureReply(sample, Arrival.steady, prebuffer),
    () => measureReply(sample, Arrival.steady, _ms300, Joining.oneStream),
  ],
  for (final sample in [Sample.pcm24k, Sample.mp3At44k]) ...[
    for (final prebuffer in [_ms100, _ms300, _ms500])
      () => measureReply(sample, Arrival.stalled, prebuffer),
    for (final joining in Joining.values)
      () => measureReply(sample, Arrival.lateSentence, _ms300, joining),
    for (final after in const [
      Duration(milliseconds: 60), // still filling the buffer
      Duration(milliseconds: 700),
      Duration(milliseconds: 1000),
      Duration(milliseconds: 1500), // in the second sentence
    ])
      () => measureInterruption(sample, after),
  ],
  for (final sample in [Sample.pcm24k, Sample.mp3At44k])
    for (var i = 0; i < 3; i++) () => measureColdStart(sample),
  if (!Platform.isLinux) () => measureFiles(Sample.mp3At44k),
];
