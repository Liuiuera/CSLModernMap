const flat = `
  <path fill="#c5e6c7" d="M0 0h28v18H0zM66 25h34v18H66z"/>
  <path stroke="#fff" stroke-width="4" d="M0 21h100M31 0v44M63 0v44M88 0v44"/>
  <path fill="none" stroke="#2877d2" stroke-width="4" d="M50 46V25q0-4 4-4h5q4 0 4-4V-2"/>`;
const tilt = `
  <path fill="#c5e6c7" d="M0 4h36L25 19H0zM72 24h28v20H86z"/>
  <path stroke="#fff" stroke-width="3" d="M0 9h100M0 21h100M37 2L9 44M59 2l9 42M69 2l33 42"/>
  <path fill="#2877d2" d="M47 45V22q0-3 4-3h9l-3-17h2l5 17q1 4-3 4h-8v22z"/>`;
const buildings = `
  <path fill="#9db2bf" d="M3 14h16v20H3zM19 7h8v16h-8zM72 10h15v18H72zM84 2h12v16H84z"/>
  <path fill="#c2d1dc" d="m19 14 5-3v18l-5 5zm8-7 4-2v15l-4 3zm60 3 5-3v16l-5 5z"/>
  <path fill="#f8fbfc" d="m3 14 5-3h16l-5 3zm16-7 4-2h8l-4 2zm53 3 5-3h15l-5 3z"/>`;
const terrain = `
  <path fill="#d4eaf6" d="M0 0h100v42H0z"/>
  <path fill="#a2cfa9" d="M0 14 16 3 35 17 59 5 79 16 90 4 100 12V42H0Z"/>
  <path fill="#74b991" d="M0 25 26 14 51 30 80 13 100 22V42H0Z"/>
  <path fill="#8bcaee" d="M0 34 100 24V42H0Z"/>
  <path stroke="#6d879c" stroke-width="4" d="M17 18v19m19-17v15m28-15v12m19-14v12M0 20h100"/>
  <path stroke="#fff" stroke-width="7" d="M0 16h100"/>
  <path fill="none" stroke="#2877d2" stroke-width="3.5" d="M50 44V20q0-4 4-4h46"/>`;
const compass = '<path fill="#d74945" d="m12 1 5 11-5-2-5 2z"/><path fill="#637884" d="m12 23 5-11-5 2-5-2z"/>';
const heading = '<path fill="currentColor" d="M11 3q1-2 2 0l8 17q.6 1.8-1 1l-8-4-8 4q-1.6.8-1-1z"/>';

function optionArt(key: string): SVGSVGElement | undefined {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  if (key === 'north' || key === 'heading') {
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.innerHTML = key === 'north' ? compass : heading;
  } else if (key === 'flat' || key === 'terrain' || key === 'buildings') {
    svg.setAttribute('viewBox', '0 0 100 42');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid slice');
    svg.innerHTML = `<rect width="100" height="42" fill="#e7eeea"/>
      ${key === 'flat' ? flat : key === 'terrain' ? terrain : tilt + buildings}
      <path fill="#1364bd" stroke="white" stroke-width="1.8" stroke-linejoin="round" d="M50 19 58 36 50 32 42 36Z"/>`;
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
    const art = optionArt(key);
    if (art) label.append(art);
    label.append(input, caption); field.append(label);
  }
  return field;
}
