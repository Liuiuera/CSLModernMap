// AFObject/CSLModernMap d81a4eade3, routing/ui.ts.
export function walkingIcon(): SVGSVGElement {
  const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  icon.setAttribute('viewBox', '0 0 24 24');
  icon.setAttribute('aria-hidden', 'true');
  icon.innerHTML = '<circle cx="14" cy="4" r="2" fill="currentColor"/><path d="m7 13 2-4 4-2 3 5 4 1m-7-5-2 7 4 6m-4-7-4 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>';
  return icon;
}

export const timelineRow = (kind: string, before: string, after: string) => {
  const row = document.createElement('div');
  row.className = 'navigation-timeline-row ' + kind;
  row.style.setProperty('--track-before', before);
  row.style.setProperty('--track-after', after);
  const rail = document.createElement('span');
  rail.className = 'navigation-timeline-rail';
  rail.setAttribute('aria-hidden', 'true');
  const marker = document.createElement('span');
  marker.className = 'navigation-timeline-marker';
  if (kind === 'walk') marker.append(walkingIcon());
  rail.append(marker);
  const content = document.createElement('div');
  content.className = 'navigation-event-content';
  row.append(rail, content);
  return {row, content};
};
