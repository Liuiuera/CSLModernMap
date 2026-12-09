import {controlIcon} from './control-icons';
import {i18n} from './i18n';

export function transitModeOptions(modes: ReadonlySet<string>, excluded: ReadonlySet<string>,
  change: (mode: string, checked: boolean) => void): HTMLLabelElement[] {
  const preferred = ['METRO', 'TRAIN', 'MONORAIL', 'BUS'];
  const ordered = [...preferred.filter(mode => modes.has(mode)), ...[...modes].filter(mode => !preferred.includes(mode)).sort()];
  return ordered.map(mode => {
    const label = document.createElement('label'), input = document.createElement('input');
    label.className = 'transit-mode-option';
    input.type = 'checkbox'; input.value = mode; input.checked = !excluded.has(mode);
    input.addEventListener('change', () => change(mode, input.checked));
    const caption = document.createElement('span'), key = 'placeMode_' + mode.toLowerCase();
    if (i18n.exists('navigation_' + key)) {
      caption.dataset.navigationKey = key; caption.textContent = i18n.t('navigation_' + key);
    } else caption.textContent = mode;
    const check = controlIcon('check'); check.classList.add('navigation-transit-option-check');
    label.append(input, caption, check);
    return label;
  });
}
