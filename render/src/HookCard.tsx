import {useLayoutEffect, useRef, useState} from 'react';
import {interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import type {Band} from './Captions';
import type {SafeBounds} from './safeZone';
import type {CaptionStyle, ClipProps, HookStyle} from './types';

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const normalize = (text: string) => text.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');

export function resolveHookStyle(hookStyle: HookStyle | undefined, captionStyle: CaptionStyle): Exclude<HookStyle, 'auto'> {
  if (hookStyle && hookStyle !== 'auto') return hookStyle;
  if (captionStyle === 'clean') return 'editorial';
  if (captionStyle === 'pill' || captionStyle === 'neon') return 'glass';
  return 'pill';
}

function pickHighlightedTokens(hook: string, explicit?: string[]): Set<string> {
  const tokens = hook.trim().split(/\s+/).filter(Boolean);
  const hookNorms = new Set(tokens.map(normalize).filter(Boolean));
  if (explicit?.length) {
    const matched = explicit.flatMap(s => s.split(/\s+/)).map(normalize).filter(t => t && hookNorms.has(t));
    if (matched.length) return new Set(matched);
  }
  const loud = tokens.filter(t => t.length >= 2 && t === t.toUpperCase() && /\p{L}/u.test(t));
  if (loud.length) return new Set(loud.slice(0, 2).map(normalize));
  const numeric = tokens.filter(t => /\d/.test(t));
  if (numeric.length) return new Set(numeric.slice(0, 2).map(normalize));
  const last = tokens.at(-1);
  return last ? new Set([normalize(last)]) : new Set();
}

function hookCenter(preferred: number, half: number, minY: number, maxY: number, faces: Band[], maxShift: number) {
  if (!half) return undefined;
  const lo = minY + half;
  const hi = Math.max(lo, maxY - half);
  const clampedPref = Math.max(lo, Math.min(hi, preferred));
  const candidates = [clampedPref, lo, hi, ...faces.flatMap(([a, b]) => [a - half - 10, b + half + 10])];
  const valid = candidates.filter(y => Math.abs(y - clampedPref) <= maxShift && y >= lo && y <= hi &&
    faces.every(([a, b]) => y + half <= a || y - half >= b));
  if (valid.length) return valid.sort((a, b) => Math.abs(a - clampedPref) - Math.abs(b - clampedPref))[0];
  return clampedPref;
}

export function HookCard({
  hook, hookStyle, hookHighlight, captionStyle, family, brand, faces, safe, divider, gaming, overlayScale, hookEnd,
  onBandChange,
}: {
  hook: string;
  hookStyle?: HookStyle;
  hookHighlight?: string[];
  captionStyle: CaptionStyle;
  family: string;
  brand?: ClipProps['brand'];
  faces: Band[];
  safe: SafeBounds;
  divider: number;
  gaming: boolean;
  overlayScale: number;
  hookEnd: number;
  onBandChange?: (band: Band | undefined) => void;
}) {
  const frame = useCurrentFrame();
  const {fps, height} = useVideoConfig();
  const time = frame / fps;
  const resolved = resolveHookStyle(hookStyle, captionStyle);
  const visible = Boolean(hook && resolved !== 'off' && time < hookEnd);
  const card = useRef<HTMLDivElement>(null);
  const [cardHeight, setCardHeight] = useState(0);

  useLayoutEffect(() => {
    if (!visible || !card.current) {
      setCardHeight(0);
      return;
    }
    const node = card.current;
    const measure = () => setCardHeight(node.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [visible, hook, resolved, gaming, overlayScale]);

  const half = cardHeight ? cardHeight / 2 + 4 : 0;
  const preferred = divider || safe.hookPreferredY;
  const maxShift = divider ? half + 18 * overlayScale : height * 0.45;
  const hookY = visible ? hookCenter(preferred, half, safe.top, safe.bottom, faces, maxShift) : undefined;

  useLayoutEffect(() => {
    onBandChange?.(hookY !== undefined && half > 0 ? [hookY - half, hookY + half] : undefined);
  }, [hookY, half, onBandChange]);

  if (!visible) return null;

  const enter = spring({fps, frame, config: {mass: 0.65, damping: 12, stiffness: 250}});
  const fadeOut = interpolate(time, [Math.max(0, hookEnd - 0.28), hookEnd], [1, 0], clamp);
  const opacity = Math.min(1, frame / Math.max(1, fps * 0.12)) * fadeOut;
  const slideY = (1 - enter) * 22 * overlayScale;
  const scale = 0.88 + 0.12 * enter;
  const accent = brand?.accent ?? (resolved === 'editorial' ? '#ffe082' : resolved === 'glass' ? '#ffce32' : '#e11d48');
  const highlights = pickHighlightedTokens(hook, hookHighlight);
  const words = hook.trim().split(/\s+/);

  if (resolved === 'editorial') {
    return <>
      <div style={{
        position: 'absolute', top: 0, left: 0, right: 0, height: height * 0.36, pointerEvents: 'none',
        background: 'linear-gradient(180deg, rgba(6,7,11,0.74) 0%, rgba(6,7,11,0.36) 55%, rgba(6,7,11,0) 100%)',
        opacity,
      }}/>
      <div ref={card} style={{
        position: 'absolute', top: hookY ?? safe.hookPreferredY, left: '50%',
        transform: `translate(-50%, calc(-50% + ${slideY}px)) scale(${0.95 + 0.05 * enter})`,
        boxSizing: 'border-box', width: safe.captionWidth, textAlign: 'center',
        padding: `${8 * overlayScale}px ${16 * overlayScale}px`,
        fontFamily: brand ? `"${brand.font}", ${family}` : `"Avenir Next", "Helvetica Neue", ${family}`,
        fontWeight: 800, fontSize: (gaming ? 52 : 66) * overlayScale, lineHeight: 1.15,
        letterSpacing: '-0.02em', color: '#ffffff',
        textShadow: '0 4px 20px rgba(0,0,0,0.85), 0 2px 6px rgba(0,0,0,0.9)',
        visibility: hookY === undefined ? 'hidden' : 'visible', opacity,
      }}>
        {words.map((w, i) => {
          const hit = highlights.has(normalize(w));
          return <span key={i} style={hit ? {
            color: accent, fontFamily: '"Didot", "Baskerville", Georgia, serif',
            fontStyle: 'italic', fontWeight: 700,
          } : undefined}>{i ? ' ' : ''}{w}</span>;
        })}
      </div>
    </>;
  }

  const isGlass = resolved === 'glass';
  return <div ref={card} style={{
    position: 'absolute', top: hookY ?? safe.hookPreferredY, left: '50%',
    transform: `translate(-50%, calc(-50% + ${slideY}px)) scale(${scale})`,
    boxSizing: 'border-box', width: 'max-content', maxWidth: safe.captionWidth, textAlign: 'center',
    padding: `${(gaming ? 12 : 18) * overlayScale}px ${26 * overlayScale}px`,
    borderRadius: 24 * overlayScale,
    background: isGlass ? 'rgba(13, 14, 20, 0.84)' : '#fbfbf8',
    border: isGlass ? `1.5px solid rgba(255,255,255,0.22)` : '1px solid rgba(15,15,20,0.08)',
    boxShadow: isGlass
      ? `0 16px 40px rgba(0,0,0,0.52), inset 0 1px 0 rgba(255,255,255,0.16)`
      : `0 14px 36px rgba(0,0,0,0.38), 0 3px 10px rgba(0,0,0,0.22)`,
    color: isGlass ? '#ffffff' : '#121318',
    fontFamily: brand ? `"${brand.font}", ${family}` : family,
    fontWeight: 900, fontSize: (gaming ? 46 : 62) * overlayScale, lineHeight: 1.16,
    letterSpacing: '-0.02em', overflowWrap: 'anywhere',
    visibility: hookY === undefined ? 'hidden' : 'visible', opacity,
  }}>
    {words.map((w, i) => {
      const hit = highlights.has(normalize(w));
      return <span key={i} style={hit ? (isGlass ? {
        color: accent, textShadow: `0 0 16px ${accent}55`,
      } : {
        color: accent,
      }) : undefined}>{i ? ' ' : ''}{w}</span>;
    })}
  </div>;
}
