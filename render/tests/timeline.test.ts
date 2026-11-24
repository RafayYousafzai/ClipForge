import assert from 'node:assert/strict';
import {test} from 'node:test';
import {gamingView} from '../src/Gaming';
import {resolveHookStyle} from '../src/HookCard';
import {safeBounds} from '../src/safeZone';
import {soundCues} from '../src/sound';
import {activeCaption, chunkWords} from '../src/timeline';
import {jumpCutZoom, musicGain, scheduleEffects} from '../src/effects';
import type {Box, ClipProps} from '../src/types';

test('source centre projects to panel centre with a webcam on either side', () => {
  for (const x of [.03, .72]) {
    const facecam: Box = [x, .04, .25, .32];
    const {view} = gamingView({start: 0, end: 40, layout: 'stack', facecam}, 'video.mp4',
      1920, 1080, 1080, 1920, .5, Infinity, []);
    const stack = view[0] as React.ReactElement;
    const {source, viewport} = stack.props.panels[0];
    const centre = viewport[0] + (1920 / 2 - source[0]) * viewport[2] / source[2];
    assert.ok(Math.abs(centre - (viewport[0] + viewport[2] / 2)) < 1e-8);
  }
});

test('a cut starts a fresh caption even when the next word repeats', () => {
  const words = [{text: 'first', start: 4.16, end: 4.28}, {text: 'went', start: 4.28, end: 6},
    {text: 'went', start: 6, end: 8}];
  assert.deepEqual(chunkWords(words, [180, 240], 30), [words.slice(0, 2), words.slice(2)]);
  assert.equal(chunkWords(words, [], 30)[0].length, 3);
});

test('only readable, started words appear and captions clear during silence', () => {
  const words = [{text: 'I!', start: 0, end: .2, chunkStart: true},
    {text: 'agree', start: .25, end: .5, chunkStart: false}];
  const chunks = chunkWords(words, [], 30);
  // Localized punctuation must preserve the chunk approved by Python.
  assert.deepEqual(chunks, [words]);
  assert.equal(activeCaption(chunks, .1), undefined);
  assert.equal(activeCaption(chunks, .25), chunks[0]);
  assert.equal(activeCaption(chunks, .5), undefined);
  words[0].text = 'Yes!';
  assert.equal(activeCaption(chunks, .1), chunks[0]);
  assert.equal(activeCaption(chunks, .21), undefined);
  assert.equal(activeCaption([[{text: '  ', start: 0, end: 1}]], .1), undefined);
});

test('replay sounds take priority over nearby impact and transition cues', () => {
  const cues = soundCues(30, 300, '', undefined, [105, 165], [], [], [90], [105, 165]);
  assert.deepEqual(cues.map(({frame, name}) => [frame, name]), [[105, 'rewind'], [165, 'bass-hit']]);
});

test('music fades on the clip clock and ducks through speech, overlap and short gaps', () => {
  const speech: [number, number][] = [[2, 3.5], [3, 4], [4.1, 5], [9, 10]];
  const gain = (f: number) => musicGain(f, 30, 360, speech);
  assert.equal(gain(0), 0);
  assert.equal(gain(359), 0);
  assert.equal(gain(6), .12);
  assert.equal(gain(30), .24);
  assert.ok(gain(58) < .24 && gain(58) > .12);
  assert.equal(gain(60), .12);
  assert.equal(gain(110), .12);
  assert.ok(gain(121) < .14);
  assert.ok(gain(154) > .12 && gain(154) < .24);
  assert.equal(gain(240), .24);
  assert.equal(gain(280), .12);
  assert.ok(gain(350) < .24);
  assert.equal(musicGain(30, 30, 300, []), .24);
});

test('one major visual per 1.5s across replay, shake, transition, sticker and emphasis', () => {
  const word = {text: 'go', start: 2, end: 2.5, emoji: '🔥'};
  const base: ClipProps = {videoSrc: '', srcWidth: 100, srcHeight: 100, durationSec: 12,
    words: [word], hook: '', emphasis: [], hypeFrames: [20, 68], reactionFrames: [120], replayFrames: [18, 55]};
  for (const effects of ['calm', 'balanced', 'hype'] as const) {
    const events = scheduleEffects({...base, effects}, 30, [word], [30, 112, 155, 201]);
    assert.equal(events[0].kind, 'replay');
    assert.ok(events.slice(1).every((e, i) => e.frame - events[i].frame >= 45));
  }
  const events = scheduleEffects({...base, hypeFrames: [], replayFrames: undefined}, 30,
    [{...word, start: 8}], [170]);
  assert.deepEqual(events.map(e => e.kind), ['sticker', 'reaction', 'whip', 'punch']);
  const cleanEvents = scheduleEffects({...base, style: 'clean', hypeFrames: [], replayFrames: undefined}, 30,
    [{...word, start: 8}], [170]);
  assert.ok(cleanEvents.every(e => e.kind !== 'sticker'));
});

test('audio envelope ducks music during non-speech laughter and bursts', () => {
  // 10 Hz envelope: quiet at t=1.0s, loud burst (1.0) at t=3.0s
  const envelope = Array.from({length: 60}, (_, i) => (i >= 28 && i <= 35 ? 1 : 0));
  const quietGain = musicGain(30, 30, 180, [], envelope);
  const laughGain = musicGain(90, 30, 180, [], envelope);
  assert.ok(quietGain > 0.22);
  assert.ok(laughGain < 0.12);
});

test('jumpCutZoom alternates framing across silence cuts and respects social safe zones', () => {
  const before = jumpCutZoom(10, [60, 120], 30, 1, true);
  const afterOne = jumpCutZoom(65, [60, 120], 30, 1, true);
  const afterTwo = jumpCutZoom(125, [60, 120], 30, 1, true);
  assert.equal(before, 1);
  assert.ok(afterOne > 1.07 && afterOne < 1.12);
  assert.equal(afterTwo, 1);
  assert.equal(jumpCutZoom(65, [60], 30, 1, false), 1);

  const verticalSafe = safeBounds('vertical', 1080, 1920, 'social');
  assert.ok(verticalSafe.top >= 250);
  assert.ok(verticalSafe.bottom <= 1450);
  assert.ok(verticalSafe.handleBottomPct >= 24);
  assert.equal(resolveHookStyle('auto', 'clean'), 'editorial');
  assert.equal(resolveHookStyle('auto', 'bold'), 'pill');
  assert.equal(resolveHookStyle('auto', 'pill'), 'glass');
});
