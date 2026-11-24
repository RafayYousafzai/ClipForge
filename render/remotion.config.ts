import {existsSync, readdirSync} from 'node:fs';
import {join} from 'node:path';
import {Config} from '@remotion/cli/config';

// Remotion compiles remotion.config.ts to a temp dir before loading, so use process.cwd() (not __dirname).
const headlessDir = join(process.cwd(), 'node_modules/.remotion/chrome-headless-shell');
const hasHeadlessShell = existsSync(headlessDir) && readdirSync(headlessDir).length > 0;
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

// Prefer Remotion's patched chrome-headless-shell (shared-memory capture, 6-12x faster on macOS).
// Fall back to desktop Chrome only when offline/not installed or explicitly requested.
if (
  process.env.CLIPFORGE_ENSURE_BROWSER !== '1' &&
  (process.env.CLIPFORGE_SYSTEM_CHROME === '1' || !hasHeadlessShell) &&
  existsSync(chrome)
) {
  Config.setBrowserExecutable(chrome);
}
