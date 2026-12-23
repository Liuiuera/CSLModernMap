const flat = `
  <path fill="#c5e6c7" d="M0 0h28v18H0zM66 25h34v18H66z"/>
  <path stroke="#fff" stroke-width="4" d="M0 21h100M31 0v44M63 0v44M88 0v44"/>`;
const tilt = `
  <path fill="#c5e6c7" d="M0 0h25L16 22H0zM78 28h22v14H85z"/>
  <path stroke="#fff" stroke-width="3" d="M0 25h100M43 0 31 42M57 0l12 42"/>`;
const buildings = `
  <path fill="#a3b8c4" d="M23 10h11v9H23zM9 27h16v13H9zM75 24h16v16H75z"/>
  <path fill="#758f9f" d="M34 10l2-6v9l-2 6zM25 27l3-9v13l-3 9zM75 24l-3-9v16l3 9z"/>
  <path fill="#f8fbfc" d="M23 10l4-6h9l-2 6zM9 27l6-9h13l-3 9zM75 24l-3-9h13l6 9z"/>`;
const terrain = `
  <path fill="#d4eaf6" d="M0 0h100v42H0z"/>
  <path fill="#a2cfa9" d="M0 14 16 3 35 17 59 5 79 16 90 4 100 12V42H0Z"/>
  <path fill="#74b991" d="M0 25 26 14 51 30 80 13 100 22V42H0Z"/>
  <path fill="#8bcaee" d="M0 34 100 24V42H0Z"/>
  <path stroke="#6d879c" stroke-width="4" d="M17 18v19m19-17v15m28-15v12m19-14v12M0 20h100"/>
  <path stroke="#fff" stroke-width="7" d="M0 16h100"/>`;
const arrow = '<path fill="#1364bd" stroke="white" stroke-width="1.8" stroke-linejoin="round" d="M50 19 58 36 50 32 42 36Z"/>';
const routeArt = (key: string) => `
  <path fill="none" stroke="#2877d2" stroke-width="3.5"
    d="${key === 'flat' ? 'M50 44V25q0-4 4-4h5q4 0 4-4V-2' : 'M50 44V0'}"/>
  ${arrow}`;
const compass = '<path fill="#d74945" d="m12 1 5 11-5-2-5 2z"/><path fill="#637884" d="m12 23 5-11-5 2-5-2z"/>';
const heading = '<path fill="currentColor" d="M11 3q1-2 2 0l8 17q.6 1.8-1 1l-8-4-8 4q-1.6.8-1-1z"/>';

function optionArt(group: string, key: string): SVGSVGElement | undefined {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  if (key === 'north' || key === 'heading') {
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.innerHTML = key === 'north' ? compass : heading;
  } else if (key === 'flat' || key === 'terrain' || key === 'tilt' || key === 'buildings') {
    svg.setAttribute('viewBox', '0 0 100 42');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid slice');
    svg.innerHTML = `<rect width="100" height="42" fill="#e7eeea"/>
      ${key === 'flat' ? flat : key === 'terrain' ? terrain : tilt + (key === 'buildings' ? buildings : '')}
      ${group === 'view' && key !== 'terrain' ? routeArt(key) : ''}`;
  } else return;
  return svg;
}

export function optionCards(group: string, keys: string[], initial: string, change: (key: string) => void) {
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
