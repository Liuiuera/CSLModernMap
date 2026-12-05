// AFObject/CSLModernMap, d81a4eade3, routing/ui.ts (lineCapsule).
import {spaceMixedText} from './text-spacing';
import {transitContrastText} from './transit-colors';

export function lineCapsule(name: string, color = '#526071'): HTMLSpanElement {
  const badge = document.createElement('span');
  badge.className = 'navigation-line-capsule';
  badge.textContent = spaceMixedText(name);
  badge.style.backgroundColor = color;
  badge.style.color = transitContrastText(color);
  return badge;
}
