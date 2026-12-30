import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_soloud/flutter_soloud.dart';

/// What the bytes of a reply are.
enum VoiceFormat {
  /// Raw signed 16-bit little-endian mono at 24 kHz.
  pcm24k,

  /// MP3 at any sample rate, which the decoder reads from the data.
  mp3,
}

/// How the sentences of a reply are put together.
enum Joining {
  /// Every sentence is a stream of its own; one starts when the one before has ended.
  streamPerSentence,

  /// The whole reply is one stream.
  oneStream,
}

/// Plays a spoken reply while it is still arriving, a sentence at a time.
///
/// It takes bytes and sentence ends and knows nothing of how they travel, so it fits
/// whatever the API ends up sending. The engine must be initialized first.
class StreamingVoice {
  StreamingVoice({
    required this.format,
    this.joining = Joining.streamPerSentence,
    this.prebuffer = const Duration(milliseconds: 300),
    this.fadeOut = const Duration(milliseconds: 15),
    this.onSentence,
    this.onStarved,
  });

  final VoiceFormat format;
  final Joining joining;

  /// Sound that must have arrived before playing starts, or resumes after running dry.
  final Duration prebuffer;

  /// Takes the click out of an interruption.
  final Duration fadeOut;

  /// A sentence's turn to play has come: where the avatar changes its expression.
  /// Only with [Joining.streamPerSentence].
  final void Function(int index)? onSentence;

  /// Playing ran dry and waits for data.
  final void Function()? onStarved;

  final _engine = SoLoud.instance;
  final _clips = <_Clip>[];
  final _done = Completer<void>();
  int _current = 0;
  bool _finished = false;
  bool _stopped = false;

  /// Completes when all of the reply has been played, or it was stopped.
  Future<void> get done => _done.future;

  /// Adds bytes of the sentence being received. Late bytes after [stop] are dropped.
  void add(Uint8List bytes) {
    if (_stopped) return;
    if (_clips.isEmpty || _clips.last.ended) _open();
    _engine.addAudioDataStream(_clips.last.source, bytes);
  }

  /// The sentence being received is complete.
  void endSentence() {
    if (_stopped || _clips.isEmpty) return;
    if (joining == Joining.streamPerSentence) _close(_clips.last);
  }

  /// The reply is complete.
  void finish() {
    if (_stopped) return;
    _finished = true;
    if (_clips.isNotEmpty) _close(_clips.last);
    _settle();
  }

  /// Stops at once and forgets what was waiting: an interruption.
  Future<void> stop() async {
    if (_stopped || _done.isCompleted) return;
    _stopped = true;
    final playing = _current < _clips.length ? _clips[_current] : null;
    final handle = playing?.handle;
    // A voice waiting for data makes no sound, and its schedule stands still.
    if (handle != null &&
        _engine.getIsValidVoiceHandle(handle) &&
        !_engine.getPause(handle)) {
      _engine.fadeVolume(handle, 0, fadeOut);
      _engine.scheduleStop(handle, fadeOut);
      await Future<void>.delayed(fadeOut + const Duration(milliseconds: 60));
    }
    for (final clip in _clips.skip(_current)) {
      await _dispose(clip);
    }
    if (!_done.isCompleted) _done.complete();
  }

  void _open() {
    final clip = _Clip(
      _clips.length,
      _engine.setBufferStream(
        maxBufferSizeDuration: const Duration(minutes: 5),
        bufferingTimeNeeds: prebuffer.inMicroseconds / 1e6,
        sampleRate: 24000,
        channels: Channels.mono,
        format: format == VoiceFormat.mp3 ? BufferType.auto : BufferType.s16le,
        onBuffering: (waiting, _, _) {
          if (waiting && !_stopped) onStarved?.call();
        },
      ),
    );
    clip.events = clip.source.soundEvents.listen((event) {
      if (event.event == SoundEventType.handleIsNoMoreValid) _played(clip);
    });
    _clips.add(clip);
    if (clip.index == _current) _play(clip);
  }

  void _play(_Clip clip) {
    clip.handle = _engine.play(clip.source);
    onSentence?.call(clip.index);
  }

  void _close(_Clip clip) {
    if (clip.ended) return;
    clip.ended = true;
    _engine.setDataIsEnded(clip.source);
  }

  void _played(_Clip clip) {
    if (_stopped || clip.index != _current) return;
    _current++;
    if (_current < _clips.length) _play(_clips[_current]);
    unawaited(_dispose(clip));
    _settle();
  }

  void _settle() {
    if (_finished && _current >= _clips.length && !_done.isCompleted) {
      _done.complete();
    }
  }

  Future<void> _dispose(_Clip clip) async {
    await clip.events?.cancel();
    try {
      await _engine.disposeSource(clip.source);
    } on Exception catch (e) {
      debugPrint('a sentence could not be disposed of: $e');
    }
  }
}

class _Clip {
  _Clip(this.index, this.source);

  final int index;
  final AudioSource source;
  SoundHandle? handle;
  StreamSubscription<StreamSoundEvent>? events;

  /// All of its data has been given.
  bool ended = false;
}
