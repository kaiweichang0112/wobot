# Streaming voice prototype

Can the app play a spoken reply while it is still arriving, on iOS and Android, as MP3
and as 24 kHz PCM? This separate app answers that with made-up data (tones, no keys, no
provider). The production app in `app/` is untouched, and nothing here is meant for `main`.

- `lib/streaming_voice.dart`: the player. It takes bytes and sentence ends, and assumes
  nothing about the API's wire format.
- `lib/fake_reply.dart`: the made-up replies and how they arrive.
- `lib/probe.dart`: records what the engine hands to the output, sample by sample.
- `lib/bench.dart`: the measurements. `integration_test/` runs them on a device; the
  app's "Measure all" button runs the same ones on a phone.

```bash
flutter run -d <device>                       # try it by ear
flutter test integration_test -d <device>     # every measurement, one JSON line each
```

`.github/workflows/streaming-voice.yml` runs them on Android 12 and 15 emulators and an
iOS simulator.

## Player

`flutter_soloud`: one engine decodes MP3 and takes raw PCM on both platforms, and it
leaves the iOS audio session to the app. The app's Flutter 3.44.6 resolves it to 4.1.7;
5.3 and later need Dart 3.13. `just_audio`, which the app uses now, plays whole files.

Each sentence is a stream of its own, started when the one before has ended. Putting the
whole reply in one stream closes the gap in PCM, but breaks MP3 in two ways that were
measured:

- The engine decodes MP3 only in blocks of more than 4 KB, so the end of a sentence is
  held back until the next one comes. When that is late, the pause falls before the last
  word instead of after it.
- When every sentence begins with an ID3 tag and a Xing header, as files written whole
  do, only the first sentence is heard.

## Results, 2026-12-30

Android 12 and 15 emulators and an iPhone simulator (macOS 26 runner), one run each; all three
agree to within about 50 ms. Three sentences of 1.2 s arrive as 100 ms of sound every
50 ms (twice as fast as they play). **That pace is an assumption, not a provider's.**
Times are read off the recorded samples, to one mix block (21 ms).

| One stream per sentence | PCM 24 kHz | MP3 44.1 kHz, 128 kb/s | MP3 24 kHz, 64 kb/s |
|---|---|---|---|
| First byte to first sound, 100 ms buffer | 0–43 ms | 291 ms, then a stutter of 54–77 ms | 281–302 ms, then a stutter of 171–192 ms |
| First byte to first sound, 300 ms buffer | 85–107 ms | 590 ms, no stutter | 601 ms, no stutter |
| Silence between sentences | 16 ms | 28–38 ms | 59 ms |
| Network stalls 400 ms, 300 ms buffer | 176–197 ms stutter | none (1 s to first sound) | not run |
| Network stalls 400 ms, 500 ms buffer | none (0.6 s to first sound) | none (1 s to first sound) | not run |
| Silent after an interruption | within 1 block, 15 ms fade included | the same | not run |

- MP3 starts later because of the 4 KB blocks: 256 ms of sound at 128 kb/s, 512 ms at
  64 kb/s. Data that arrives faster shortens this in proportion.
- MP3's silence between sentences is mostly the encoder's own padding.
- With all the data at hand, the player itself takes 3–50 ms (PCM) or 26–55 ms (MP3).
- After an interruption, bytes that still arrive are dropped, and the next reply plays
  clean.
- The way the app plays now (a file per sentence, `just_audio`) spends 120–215 ms per
  sentence beyond its sound, and 0.3–1.2 s on the first. This is timed by the clock, so
  it is not strictly comparable.

Suggested: one stream per sentence and a 300 ms buffer to begin with, set for good once
the real provider's pace is measured over a mobile network.

## Left for real phones

Simulators have no real speaker, microphone, radio or phone-grade scheduling.

1. The delay of the speaker, wired headphones and Bluetooth after the engine's output:
   it adds to both the first sound and an interruption.
2. Stutter on Wi-Fi and 4G/5G with the real API, which decides the buffer.
3. Speech recognition, then playing, then recognition again: loudness, speaker or
   earpiece, and whether the first word is cut.
4. Whether the microphone hears the reply, if the user is to interrupt by voice.
5. Calls, alarms, other apps' sound, headphones plugged in or out, the screen locking.
6. Playing while the avatar moves and the camera follows a face, on the oldest phone
   supported.
7. Clicks at an interruption and between sentences, by ear, with real speech.
8. Battery: on Android this engine keeps the output running while it is initialized;
   on iOS it stops it when nothing plays.
