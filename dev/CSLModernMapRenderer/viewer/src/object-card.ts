import {LngLat, Map, Popup} from 'maplibre-gl';
import {setButtonContent} from './control-icons';
import {i18n} from './i18n';
import './object-card.css';

export function showObjectCard(map: Map, location: LngLat, name: string, kind: string,
  edit: () => void, route?: () => void): Popup {
  const popup = new Popup({className: 'map-object-card', closeButton: false, closeOnClick: false,
    maxWidth: 'min(280px, calc(100vw - 32px))', offset: 12});
  const card = document.createElement('section');
  card.setAttribute('aria-label', name);
  const title = document.createElement('h2');
  title.textContent = name;
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'map-object-card-close';
  close.textContent = '×';
  close.setAttribute('aria-label', i18n.t('controls_close'));
  close.addEventListener('click', () => { popup.remove(); map.getCanvas().focus(); });
  card.append(title, close);
  if (kind && kind !== name) {
    const subtitle = document.createElement('p');
    subtitle.textContent = kind;
    card.append(subtitle);
  }
  const actions = document.createElement('div');
  actions.className = 'map-object-card-actions';
  const editButton = document.createElement('button');
  editButton.type = 'button';
  editButton.textContent = i18n.t('objectCard_edit');
  editButton.addEventListener('click', () => { popup.remove(); edit(); });
  actions.append(editButton);

  const routeButton = document.createElement('button');
  routeButton.type = 'button';
  routeButton.className = 'map-object-card-route';
  setButtonContent(routeButton, i18n.t('objectCard_route'), 'route');
  routeButton.disabled = !route;
  if (route) routeButton.addEventListener('click', () => {
    popup.remove(); route();
    map.getCanvas().focus();
  });
  actions.append(routeButton);
  card.append(actions);
  return popup.setLngLat(location).setDOMContent(card).addTo(map);
}
