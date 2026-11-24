import {Composition} from 'remotion';
import {Clip} from './Clip';
import {outputSizes, type ClipProps} from './types';

const defaults: ClipProps = {
  videoSrc: '', srcWidth: 1920, srcHeight: 1080, fps: 30, durationSec: 3,
  crop: [{t: 0, x: 0.5}], hook: 'Where does the time go?',
  words: [
    {text: 'Watch', start: 0.2, end: 0.8},
    {text: 'this', start: 0.85, end: 1.3},
    {text: 'moment.', start: 1.35, end: 2.5},
  ],
  emphasis: ['moment'],
};

export const Root = () => (
  <Composition id="Clip" component={Clip} width={1080} height={1920}
    fps={30} durationInFrames={90} defaultProps={defaults}
    calculateMetadata={({props}) => {
      const fps = props.fps ?? 30;
      return {
        ...outputSizes[props.format ?? 'vertical'],
        fps,
        durationInFrames: Math.ceil(props.durationSec * fps),
      };
    }}
  />
);
