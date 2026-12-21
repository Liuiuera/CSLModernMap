import {i18n} from './i18n';
import {controlIcon, setButtonContent} from './control-icons';
import {fromGeo, metersPerDegree} from './routing/geometry';
import type {NavigationControl} from './routing/ui';
import {placeAnchor, placeIcon} from './search-map';
import {navigationPlace, placeContext, type Candidate, type SearchFeature} from './preview-search';

function contains([x, y]: number[], ring: number[][]) {
  let inside = false;
  for (let i = 1; i < ring.length; i++) {
    const [a, b] = ring[i-1], [c, d] = ring[i];
    if ((b > y) !== (d > y) && x < (c-a)*(y-b)/(d-b)+a) inside = !inside;
  }
  return inside;
}

function districtAt(point: number[], districts: SearchFeature[]) {
  return districts.find(({geometry}) => {
    const polygons = geometry.type === 'Polygon' ? [geometry.coordinates]
      : geometry.type === 'MultiPolygon' ? geometry.coordinates : [];
    return polygons.some(([outer, ...holes]) => contains(point, outer) && !holes.some(hole => contains(point, hole)));
  })?.properties.name;
}

// 场景中的建筑为单环，横纵轴使用同一游戏米制比例。
function footprint(ring: number[][]) {
  let sum = 0;
  for (let i = 1; i < ring.length; i++)
    sum += ring[i-1][0] * ring[i][1] - ring[i][0] * ring[i-1][1];
  return Math.abs(sum) * metersPerDegree ** 2 / 2;
}

export function renderPlace(panel: HTMLElement, item: Candidate, icons: Map<string, ImageData>,
  districts: SearchFeature[], navigation: NavigationControl, back: (() => void) | undefined,
  close: () => void, edit?: () => void) {
  const {geometry, properties: p} = item.feature;
  const anchor = placeAnchor(item.feature), position = fromGeo(anchor);
  const bar = document.createElement('div'); bar.className = 'preview-detail-heading';
  const heading = document.createElement('h2'); heading.tabIndex = -1;
  heading.id = 'preview-place-title'; heading.textContent = item.name;
  panel.setAttribute('aria-labelledby', heading.id);
  if (back) {
    const button = document.createElement('button'); button.type = 'button';
    setButtonContent(button, i18n.t('controls_back'), 'arrow-back-up'); button.onclick = back;
    bar.append(button);
  }
  const dismiss = document.createElement('button'); dismiss.type = 'button';
  setButtonContent(dismiss, i18n.t('controls_close'), 'x'); dismiss.onclick = close;
  bar.append(placeIcon(item, icons), heading, dismiss);

  const body = document.createElement('div'); body.className = 'navigation-station-lines';
  const category = document.createElement('div'); category.className = 'place-category';
  category.textContent = item.categoryName || i18n.t('controls_' + item.kind);
  if (item.categoryLocale) category.lang = item.categoryLocale;
  const location = document.createElement('div'); location.className = 'place-location';
  const context = item.kind === 'building' && !p.districtName
    ? placeContext(p, item.name, districtAt(anchor, districts)) : item.context;
  const coordinates = `X ${Math.round(position[0])}   Z ${Math.round(position[2])}`;
  location.append(controlIcon('map-pin'), context || coordinates);
  body.append(category, location);
  const info = document.createElement('dl');
  function metric(key: string, value: number, unit: string) {
    const label = document.createElement('dt'), number = document.createElement('dd');
    label.textContent = i18n.t(key);
    number.textContent = value.toLocaleString(i18n.language, {maximumFractionDigits: 1}) + ' ' + unit;
    info.append(label, number);
  }
  if (item.kind === 'building') {
    if (p.height_m > 0) metric('place_height', p.height_m, 'm');
    if (geometry.type === 'Polygon') metric('place_footprint', footprint(geometry.coordinates[0]), 'm²');
  }
  if (info.childElementCount) body.append(info);
  if (navigation.available && (geometry.type === 'Point' || p.navigationAnchor)) {
    const actions = document.createElement('div'); actions.className = 'navigation-place-actions';
    for (const side of ['origin', 'destination'] as const) {
      const button = document.createElement('button'); button.type = 'button';
      setButtonContent(button, i18n.t(side === 'origin' ? 'navigation_start' : 'navigation_end'),
        side === 'origin' ? 'map-pin' : 'flag');
      button.onclick = () => navigation.choosePlace(side, position, navigationPlace(item));
      actions.append(button);
    }
    body.append(actions);
  }
  if (edit) {
    const button = document.createElement('button'); button.type = 'button';
    button.className = 'place-edit'; button.textContent = i18n.t('objectCard_edit'); button.onclick = edit;
    body.append(button);
  }
  panel.replaceChildren(bar, body); panel.hidden = false;
  heading.focus({preventScroll: true});
}
