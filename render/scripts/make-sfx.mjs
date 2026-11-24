// Render deterministic, 48 kHz stereo 16-bit PCM studio SFX. Run with: node scripts/make-sfx.mjs
import {writeFileSync} from 'node:fs';

const rate = 48000;
const tau = 2 * Math.PI;

function writeStereo(name, seconds, render) {
  const frames = Math.round(seconds * rate);
  const wav = Buffer.alloc(44 + frames * 4);
  wav.write('RIFF');
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);      // PCM
  wav.writeUInt16LE(2, 22);      // stereo
  wav.writeUInt32LE(rate, 24);
  wav.writeUInt32LE(rate * 4, 28);
  wav.writeUInt16LE(4, 32);
  wav.writeUInt16LE(16, 34);
  wav.write('data', 36);
  wav.writeUInt32LE(frames * 4, 40);
  for (let i = 0; i < frames; i++) {
    const t = i / rate;
    const edge = Math.min(1, t / .003, (seconds - t) / .012);
    const [l, r] = render(t, i, frames);
    const cl = Math.max(-1, Math.min(1, edge * l));
    const cr = Math.max(-1, Math.min(1, edge * r));
    wav.writeInt16LE(Math.round(32767 * cl), 44 + i * 4);
    wav.writeInt16LE(Math.round(32767 * cr), 44 + i * 4 + 2);
  }
  writeFileSync(new URL('../public/sfx/' + name + '.wav', import.meta.url), wav);
}

function rng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 31 - 1;
  };
}

// 1. Sub cinematic impact (punchy low boom + warm transient thump)
{
  const rand = rng(101);
  let lp = 0;
  writeStereo('bass-hit', .48, t => {
    const sub = Math.sin(tau * (44 * t + 3.2 * (1 - Math.exp(-34 * t)))) * Math.exp(-7.5 * t);
    const punch = Math.sin(tau * (115 * t + 1.4 * (1 - Math.exp(-55 * t)))) * Math.exp(-26 * t);
    lp += .18 * (rand() - lp);
    const air = lp * Math.exp(-22 * t) * .28;
    const v = Math.tanh(1.25 * (.78 * sub + .36 * punch + air));
    return [v, v * .98];
  });
}

// 2. Soft airy film whoosh (stereo panned swept bandpass noise)
{
  const randL = rng(202), randR = rng(203);
  let lpL = 0, hpL = 0, lpR = 0, hpR = 0;
  writeStereo('whoosh', .34, t => {
    const env = Math.sin(Math.PI * t / .34) ** 1.6;
    const cut = .04 + .28 * Math.sin(Math.PI * t / .34);
    lpL += cut * (randL() - lpL);
    hpL += .015 * (lpL - hpL);
    lpR += cut * (randR() - lpR);
    hpR += .015 * (lpR - hpR);
    const pan = .35 + .3 * (t / .34);
    const sL = (lpL - hpL) * env * 1.65 * (1 - pan);
    const sR = (lpR - hpR) * env * 1.65 * pan;
    return [sL, sR];
  });
}

// 3. Crisp UI bubble pop (warm upward pitch flick)
writeStereo('pop', .11, t => {
  const f = 320 * t + 18 * (1 - Math.exp(-65 * t));
  const v = (.68 * Math.sin(tau * f) + .22 * Math.sin(tau * 2 * f)) * Math.exp(-42 * t);
  return [v, v * .96];
});

// 4. Subtle tactile tick/click (low-fatigue woodblock-like accent)
writeStereo('click', .045, t => {
  const v = (.55 * Math.sin(tau * 980 * t) + .25 * Math.sin(tau * 1820 * t)) * Math.exp(-135 * t);
  return [v, v];
});

// 5. Tension riser (filtered noise swell + subtle tonal shimmer)
{
  const randL = rng(505), randR = rng(506);
  let lpL = 0, lpR = 0;
  writeStereo('riser', 1.0, t => {
    const env = t ** 2.2;
    const cut = .02 + .35 * (t ** 1.6);
    lpL += cut * (randL() - lpL);
    lpR += cut * (randR() - lpR);
    const tone = .22 * Math.sin(tau * (180 * t + 260 * t ** 2)) * (.8 + .2 * Math.sin(tau * 4 * t));
    return [(.65 * lpL + tone) * env, (.65 * lpR + tone) * env];
  });
}

// 6. Tape rewind / scratch sweep
{
  const rand = rng(314159);
  let lp = 0;
  writeStereo('rewind', .32, t => {
    const cut = Math.max(.02, .45 - 1.15 * t);
    lp += cut * (rand() - lp);
    const pitch = .32 * Math.sin(tau * (620 * t - 780 * t * t));
    const env = Math.sin(Math.PI * t / .32) ** 1.8;
    return [(lp * .8 + pitch) * env, (lp * .75 - pitch * .3 + pitch * .8) * env];
  });
}
