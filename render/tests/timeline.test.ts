import assert from 'node:assert/strict';
import {test} from 'node:test';
import {gamingView} from '../src/Gaming';
import {chunkWords} from '../src/timeline';
import type {Box} from '../src/types';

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

test('the replay starts a fresh caption even when it repeats the last spoken word', () => {
  const words = [{text: 'first', start: 4.16, end: 4.28}, {text: 'went', start: 4.28, end: 6},
    {text: 'went', start: 6, end: 8}];
  assert.deepEqual(chunkWords(words, [180, 240], 30), [words.slice(0, 2), words.slice(2)]);
  assert.equal(chunkWords(words, [], 30)[0].length, 3);
});
