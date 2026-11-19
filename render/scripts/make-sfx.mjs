// Render deterministic, mono 16-bit PCM effects. Run with node scripts/make-sfx.mjs.
import {writeFileSync} from 'node:fs';

const rate = 44100;
const tau = 2 * Math.PI;
function write(name, seconds, sample) {
  const frames = Math.round(seconds * rate);
  const wav = Buffer.alloc(44 + frames * 2);
  wav.write('RIFF');
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(rate, 24);
  wav.writeUInt32LE(rate * 2, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write('data', 36);
  wav.writeUInt32LE(frames * 2, 40);
  for (let i = 0; i < frames; i++) {
    const t = i / rate;
    const edge = Math.min(1, t / .003, (seconds - t) / .01);
    wav.writeInt16LE(Math.round(32767 * edge * sample(t)), 44 + i * 2);
  }
  writeFileSync(new URL('../public/sfx/' + name + '.wav', import.meta.url), wav);
}
write('bass-hit', .38, t => .85 * Math.exp(-12 * t) * Math.sin(tau * (50 * t + 2 * (1 - Math.exp(-29 * t)))));
write('click', .045, t => .65 * Math.exp(-125 * t) * Math.sin(tau * 1160 * t));
write('riser', 1, t => .5 * t ** 2 * Math.sin(tau * (160 * t + 290 * t ** 2))
  * (.75 + .25 * Math.sin(tau * 3 * t)));
// Descending filtered noise with a short rising envelope and a soft release.
let seed = 314159, noise = 0;
write('rewind', .32, t => {
  seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
  noise += (.8 - 2 * t) * (seed / 2 ** 31 - 1 - noise);
  return noise * Math.sin(Math.PI * t / .32) ** 2;
});
