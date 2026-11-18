import {existsSync} from 'node:fs';
import {Config} from '@remotion/cli/config';

const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (existsSync(chrome)) {
  Config.setBrowserExecutable(chrome);
}
