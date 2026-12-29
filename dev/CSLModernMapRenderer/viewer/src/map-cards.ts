const flat = `
  <path fill="var(--card-green,#c5e6c7)" d="M0 0h28v18H0zM66 25h34v18H66z"/>
  <path stroke="var(--card-street,#fff)" stroke-width="4" d="M0 21h100M31 0v44M63 0v44M88 0v44"/>`;
const tilt = `
  <path fill="var(--card-green,#c5e6c7)" d="M0 0h25L16 22H0zM78 28h22v14H85z"/>
  <path stroke="var(--card-street,#fff)" stroke-width="3" d="M0 25h100M43 0 31 42M57 0l12 42"/>`;
const buildings = `
  <path fill="var(--card-wall,#a3b8c4)" d="M23 10h11v9H23zM9 27h16v13H9zM75 24h16v16H75z"/>
  <path fill="var(--card-side,#758f9f)" d="M34 10l2-6v9l-2 6zM25 27l3-9v13l-3 9zM75 24l-3-9v16l3 9z"/>
  <path fill="var(--card-roof,#f8fbfc)" d="M23 10l4-6h9l-2 6zM9 27l6-9h13l-3 9zM75 24l-3-9h13l6 9z"/>`;
const terrain = `
  <path fill="var(--card-sky,#d4eaf6)" d="M0 0h100v42H0z"/>
  <path fill="var(--card-hill,#a2cfa9)" d="M0 14 16 3 35 17 59 5 79 16 90 4 100 12V42H0Z"/>
  <path fill="var(--card-ridge,#74b991)" d="M0 25 26 14 51 30 80 13 100 22V42H0Z"/>
  <path fill="var(--card-river,#8bcaee)" d="M0 34 100 24V42H0Z"/>
  <path stroke="#6d879c" stroke-width="4" d="M17 18v19m19-17v15m28-15v12m19-14v12M0 20h100"/>
  <path stroke="var(--card-street,#fff)" stroke-width="7" d="M0 16h100"/>`;
const arrow = '<path fill="#1364bd" stroke="white" stroke-width="1.8" stroke-linejoin="round" d="M50 19 58 36 50 32 42 36Z"/>';
const routeArt = (key: string) => `
  <path fill="none" stroke="#2877d2" stroke-width="3.5"
    d="${key === 'flat' ? 'M50 44V25q0-4 4-4h5q4 0 4-4V-2' : 'M50 44V0'}"/>
  ${arrow}`;
const compass = '<path fill="#d74945" d="m12 1 5 11-5-2-5 2z"/><path fill="#637884" d="m12 23 5-11-5 2-5-2z"/>';
const heading = '<path fill="currentColor" d="M11 3q1-2 2 0l8 17q.6 1.8-1 1l-8-4-8 4q-1.6.8-1-1z"/>';

// Abstracted directly from real Quandu (泉都) central geometry:
// 泉都岛 river island & confluence, 枫树商场 / 野玫瑰公园 / 南田绿地,
// 泉湖高速 / 滨湖联络线 / 泉都北绕城高速 / 机场高速, and surrounding urban avenues.
const quanduWater =
  'M25.7 45L26.1 36.5 16.2 18 20.4 1.9 19.5-3H30.8l.7 1.3L28.6 10.1l2.5 5.7-2 3.7 1.5 5.7-3.2 8 1 3.8 1.8.6 3.4-5.6 4.1-1.2 2.8-4.2 3.2-.9 7.4 3.5 8-.4 2.7 1.3 5.4 5 1.2 7.3 1.8 2.6h-3.1l-2.1-8.6-5.3-5.2-10.2-.5-5.8-2.9-8.6 5.5-1.9 4-3.7 2.3-.9 5.4Z' +
  'M26.7 31.4 29.5 25.9 28.2 18.6 30.1 15.9 27.5 9.4 28.8 6 28.6 3.2 30.5-.3 28.1-3 22.7-1.7 21.4 7.3 17.9 16.5 19.5 21.6 24.8 28.2 25.5 32.4Z';
const quanduParks =
  'M29.5 45l.2-7.9 4.1-.3 2.3-3.7 4.6-.3-.2 9.7 2.3 2.5Z' +
  'M70.8 11.7 59.6 12.4 58.2 9.3 65.9 5.8 69.4 7.8Z' +
  'M70.8 15.8 69.9 19.6 65.4 20.5 65.7 14.4 69.5 13.1Z';
const quanduUrbanBlocks = `
  <path d="M35 2h22v19H35Z"/>
  <path d="M35 22h18l9 5H43l-8 4Z"/>
  <path d="M2 10l12 3-2 15-10-4Z"/>
  <path d="M77 16l13 1 8 19-16 3-11-11Z"/>
  <path d="M21 5l6-1-1 16-4 4-3-8Z"/>`;
const quanduAvenues =
  'M-4 6 3.1 9.1 6.2 6.6 14.9 11.8M14.9 11.8 16.6 4.7 14.8-4' +
  'M25.4 3.3 21.5 13.6 22 18.1 23.8 20.8M30.4 4.1 30.7 8.1 29 10.2 31.8 12.5 31.6 16.6 29.7 19.2 30.5 22.2' +
  'M41.4 5v8.7h4.1L43.8 5M34 11h24M48 4v18M58.4 10.9 65.6 5.8 67.5 6.2 70.4 11.1' +
  'M70.7 14.4 69.9 24.9 71.5 28.1M53.1 31.6 47.2 39.7 45.6 45' +
  'M103 23 96.2 31.4 89.4 35.8M78 25 89 35';
const quanduHighways =
  'M35.4-3 34.4 2.7 32.6 7.4 32.6 18.4 34.6 21.5 53.2 22.9 58.6 24.4 68.3 30.7 79.5 41.8 97.1 40.9 103 41.5' +
  'M32.6 15.6 21.1 16.4 14.3 20.4 11.7 26.9 13.7 36.8 7.5 41 5 45' +
  'M75.1-3 76.7 13.2 79.2 14.8 89.8 15.2 101.3 37.5 103 41' +
  'M66.5 32.8 61.5 38.3 55 45';

const quanduDistrict = `
  <rect width="100" height="42" fill="var(--card-land,#f2efe5)"/>
  <g fill="var(--card-block,#e5e2d8)">${quanduUrbanBlocks}</g>
  <path fill="var(--card-park,#b7d99e)" d="${quanduParks}"/>
  <path fill="var(--card-water,#7ccde8)" fill-rule="evenodd" d="${quanduWater}"/>
  <path fill="none" stroke="var(--card-local-road,#ffffff)" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round" d="${quanduAvenues}"/>
  <path fill="none" stroke="var(--card-highway,#efc16c)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" d="${quanduHighways}"/>`;

const overlays: Record<string, string> = {
  standard: '',
  traffic: `<g fill="none" stroke-width="2.9" stroke-linecap="round" stroke-linejoin="round">
    <path stroke="#23ae76" d="M35.4-3 34.4 2.7 32.6 7.4 32.6 18.4 34.6 21.5 53.2 22.9"/>
    <path stroke="#f0a824" d="M53.2 22.9 58.6 24.4 68.3 30.7 79.5 41.8 97.1 40.9"/>
    <path stroke="#e5483f" d="M32.6 15.6 21.1 16.4 14.3 20.4 11.7 26.9 13.7 36.8"/>
    <path stroke="#23ae76" d="M75.1-3 76.7 13.2 79.2 14.8 89.8 15.2 101.3 37.5"/>
    <path stroke="#f0a824" d="M66.5 32.8 61.5 38.3 55 45"/></g>`,
  transit: `<g fill="none" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
    <path stroke="#2a67d6" d="M13.6 13.7 21.5 15.8 31.1 22.8 38.6 24.7 46.4 33.4 70.9 44.3"/>
    <path stroke="#d9467a" d="M39.3 6.7 39.7 13 38.6 24.7 69.9 24.9 77.4 20 92.7 16.4"/>
    <path stroke="#1f9d6c" d="M75.4 33 79.3 26.3 77.4 20 81.1 37.7"/></g>
    <g fill="var(--card-transit-fill,#fff)" stroke-width="1.2">
      <circle cx="13.6" cy="13.7" r="2.1" stroke="#2a67d6"/>
      <circle cx="31.1" cy="22.8" r="2.2" stroke="#2a67d6"/>
      <circle cx="38.6" cy="24.7" r="2.6" stroke="#254fa0"/>
      <circle cx="39.3" cy="6.7" r="2.1" stroke="#d9467a"/>
      <circle cx="77.4" cy="20" r="2.4" stroke="#1f9d6c"/>
      <circle cx="92.7" cy="16.4" r="2.1" stroke="#d9467a"/>
    </g>`,
  satellite: `<rect width="100" height="42" fill="#6f7d58"/>
    <g fill="#5b6a48">${quanduUrbanBlocks}</g>
    <path fill="#456b43" d="${quanduParks}"/>
    <path fill="#2d5f73" fill-rule="evenodd" d="${quanduWater}"/>
    <path fill="none" stroke="#c8c2ac" stroke-width="1.15" stroke-linecap="round" stroke-linejoin="round" opacity=".82" d="${quanduAvenues}"/>
    <path fill="none" stroke="#dfd3b0" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" opacity=".9" d="${quanduHighways}"/>`,
  default: `<circle cx="50" cy="21" r="12.5" fill="var(--action-ink,#1769bd)"/>
    <path fill="none" stroke="var(--tile-bg,#fff)" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"
      d="M43.5 19.2a6.8 6.8 0 1 1 .7 5.5M43.5 14.2v5h5"/>`,
};

function optionArt(group: string, key: string): SVGSVGElement | undefined {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  if (group === 'preset') {
    svg.setAttribute('viewBox', '0 0 100 42');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid slice');
    svg.innerHTML = key === 'satellite' ? overlays.satellite : quanduDistrict + (overlays[key] ?? '');
  } else if (key === 'north' || key === 'heading') {
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.innerHTML = key === 'north' ? compass : heading;
  } else if (key === 'flat' || key === 'terrain' || key === 'tilt' || key === 'buildings') {
    svg.setAttribute('viewBox', '0 0 100 42');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid slice');
    svg.innerHTML = `<rect width="100" height="42" fill="var(--card-base,#e7eeea)"/>
      ${key === 'flat' ? flat : key === 'terrain' ? terrain : tilt + (key === 'buildings' ? buildings : '')}
      ${group === 'view' && key !== 'terrain' ? routeArt(key) : ''}`;
  } else return;
  return svg;
}

export function optionCards<K extends string>(group: string, keys: readonly K[], initial: string, change: (key: K) => void) {
  const field = document.createElement('fieldset'); field.dataset.simulationLabel = group;
  field.className = 'map-cards';
  for (const key of keys) {
    const label = document.createElement('label'), input = document.createElement('input');
    input.type = 'radio'; input.name = group; input.value = key; input.checked = key === initial;
    input.onchange = () => change(key);
    const caption = document.createElement('span'); caption.dataset.simulationKey = key;
    const art = optionArt(group, key);
    if (art) label.append(art);
    label.append(input, caption); field.append(label);
  }
  return field;
}
