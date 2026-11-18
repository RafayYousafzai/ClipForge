#!/bin/bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$root/input"
tmp=$(mktemp -d "$root/input/.test-video.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

cat > "$tmp/stories.txt" <<'STORIES'
I once spent a week trying to make a queue disappear. Every morning, thirty people waited outside our bakery. We bought a faster till. The queue stayed. We moved the bread closer to the counter. Still thirty people. On Friday I stood outside instead of behind the till. Everyone was reading the little menu taped to the register, one person at a time. I wrote the six choices on a chalkboard and put it by the door. By nine the pavement was empty. The slowest machine in our bakery had been a piece of paper.

The map said the lake was half a mile away. My sister had already unpacked her swimsuit when we reached a field full of sheep. We walked back to the fork and checked the map again. Same blue shape, same little bridge. A farmer stopped his tractor and asked what year our map was printed. The lake had been drained before either of us was born. He opened a gate and showed us a line of white shells in the mud. We never went swimming, but I still keep one of those shells beside the map.

Our school telescope found its first planet in broad daylight. A kid at the back of the room noticed that our cardboard model of the solar system cast a tiny moving shadow on the wall. The globe was still. The cardboard was still. We finally realized the sun itself was moving across the window. She marked the shadow with tape every ten minutes. By lunch, the wall had turned into a clock. The telescope stayed in its box that day. The best observation came from the only person looking in the opposite direction.

The loudest night in my apartment began when the power went out. Without the refrigerator running, I heard a steady drip above the hallway. I put a mug under it and knocked upstairs. Nobody answered. By the time the caretaker arrived, the mug was full and a thin line of water had reached the light fixture. He found a cracked pipe behind a cabinet. Later he asked how I had spotted it so early. I played him a recording from the night before. Under the hum of the fridge, the drip had been there all along.

My grandfather could tell which key opened the shed in total darkness. I thought he had memorized every notch. One evening he handed me the ring and turned off the light. I felt around for scratches and sharp edges until he laughed. Try lifting them, he said. One key had an extra washer hanging from it. It was the only one heavy enough to swing straight down. He had forgotten the pattern years earlier. What looked like an extraordinary memory was actually a very ordinary washer.
STORIES
say -r 150 -f "$tmp/stories.txt" -o "$tmp/narration.aiff"
duration=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$tmp/narration.aiff")
if ! awk -v seconds="$duration" 'BEGIN {exit !(seconds + 0 > 0)}'; then
  echo "macOS say produced no audio. Check that a speech voice is available." >&2
  exit 1
fi
ffmpeg -hide_banner -loglevel error -f lavfi -i 'testsrc2=size=1920x1080:rate=30' \
  -i "$tmp/narration.aiff" -map 0:v -map 1:a -t "$duration" \
  -c:v libx264 -preset ultrafast -crf 26 -pix_fmt yuv420p -c:a aac -movflags +faststart "$tmp/test.mp4"
mv "$tmp/test.mp4" "$root/input/test.mp4"
echo "$root/input/test.mp4"
