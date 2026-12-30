#!/usr/bin/env bash
# Regenerates assets/: three "sentences" of 1.2 s, each a steady tone of its own pitch,
# so any silence in what is played is a gap the player made. No speech, no provider.
set -euo pipefail
cd "$(dirname "$0")/../assets"
rm -f ./*.mp3
i=0
for hz in 440 550 660; do
  src=(-hide_banner -loglevel error -f lavfi -i "sine=frequency=$hz:duration=1.2" -af volume=12dB -ac 1)
  plain=(-write_xing 0 -id3v2_version 0 -map_metadata -1 -fflags +bitexact)
  ffmpeg "${src[@]}" -ar 24000 -b:a 64k "${plain[@]}" "mp3_24k_$i.mp3"
  ffmpeg "${src[@]}" -ar 44100 -b:a 128k "${plain[@]}" "mp3_44k_$i.mp3"
  # As a file written whole: an ID3 tag and a Xing header before the sound.
  ffmpeg "${src[@]}" -ar 44100 -b:a 128k -metadata title=tone "mp3_tagged_$i.mp3"
  i=$((i + 1))
done
