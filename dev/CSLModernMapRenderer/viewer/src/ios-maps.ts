import {i18n} from './i18n';
import {controlIcon} from './control-icons';
import ionicons from '../../resources/ios/ionicons.json';
import './ios-maps.css';

export type IosMapsController = {
  collapseSearch: () => boolean;
  setCity: (name: string) => void;
};

function readInitialCity(): string {
  const script = document.getElementById('cmm-city');
  if (script?.textContent) {
    try {
      const data = JSON.parse(script.textContent);
      if (typeof data?.city === 'string' && data.city.trim()) return data.city.trim();
    } catch { /* Ignore malformed metadata. */ }
  }
  const title = document.title.replace(/\s*[-–·|].*$/, '').trim();
  return title && !/^CSLModernMap(\s+Preview)?$/i.test(title) ? title : '';
}

// Non-touch adapter (click, keyboard, mouse drag) over a native CSS scroll-snap container.
// Touch input bypasses this completely and uses browser-native scroll-snap inertia & bounce.
function wireSnapHandle(
  scroller: HTMLElement,
  handle: HTMLElement,
  stops: () => number[],
  currentIndex: () => number,
  goTo: (index: number) => void,
  toggle: () => void,
  invertDir: () => boolean,
): void {
  let startY = 0, startTop = 0, moved = false;
  handle.onpointerdown = e => {
    if (e.pointerType === 'touch' || !e.isPrimary || e.button !== 0) return;
    if (stops().length < 2) return;
    startY = e.clientY;
    startTop = scroller.scrollTop;
    moved = false;
    handle.setPointerCapture(e.pointerId);
  };
  handle.onpointermove = e => {
    if (!handle.hasPointerCapture(e.pointerId)) return;
    const dy = e.clientY - startY;
    if (!moved && Math.abs(dy) > 4) {
      moved = true;
      scroller.style.scrollSnapType = 'none';
    }
    if (moved) scroller.scrollTop = startTop - dy;
  };
  const finish = (e: PointerEvent, commit: boolean) => {
    if (!handle.hasPointerCapture(e.pointerId)) return;
    handle.releasePointerCapture(e.pointerId);
    scroller.style.scrollSnapType = '';
    if (!moved) return;
    const list = stops();
    const dy = e.clientY - startY;
    const cur = currentIndex();
    if (commit && Math.abs(dy) > 24) {
      const dir = (dy < 0 ? 1 : -1) * (invertDir() ? -1 : 1);
      goTo(cur + dir);
    } else {
      let best = cur, dist = Infinity;
      list.forEach((pos, idx) => {
        const d = Math.abs(scroller.scrollTop - pos);
        if (d < dist) { dist = d; best = idx; }
      });
      goTo(best);
    }
  };
  handle.onpointerup = e => finish(e, true);
  handle.onpointercancel = e => { finish(e, false); moved = false; };
  handle.onclick = e => {
    if (moved && e.detail) { moved = false; return; }
    toggle();
  };
  handle.onkeydown = e => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    const dir = (e.key === 'ArrowUp' ? 1 : -1) * (invertDir() ? -1 : 1);
    goTo(currentIndex() + dir);
  };
}

function setupRouteSheet(nav: HTMLElement, bottomSheet: MediaQueryList, reduced: MediaQueryList): void {
  const panel = nav.querySelector<HTMLElement>('.navigation-panel');
  const fields = nav.querySelector<HTMLElement>('.navigation-search');
  const modes = nav.querySelector<HTMLElement>('.navigation-modes');
  const heading = panel?.querySelector<HTMLElement>('.navigation-heading');
  if (!panel || !heading || !fields || !modes) return;

  const title = document.createElement('button');
  title.type = 'button';
  title.className = 'route-grip';
  const translateTitle = () => { title.textContent = i18n.t('navigation_title'); };
  translateTitle();
  i18n.on('languageChanged', translateTitle);
  heading.prepend(title);

  for (const key of ['car', 'bus'] as const) {
    const svg = modes.querySelector<SVGSVGElement>(`[data-preview-icon="${key}"] svg`);
    if (!svg) continue;
    svg.setAttribute('viewBox', '0 0 512 512');
    const filled = key === 'car' ? ionicons.carFilled : ionicons.busFilled;
    svg.innerHTML = `<g class="outline">${ionicons[key]}</g><g class="filled">${filled}</g>`;
  }
  modes.after(fields);

  const tools = panel.querySelector<HTMLElement>('.navigation-tools');
  const actions = panel.querySelector<HTMLElement>(':scope > .navigation-actions');
  const simulate = actions?.querySelector<HTMLElement>('.navigation-simulate');
  const list = panel.querySelector<HTMLElement>('.navigation-routes');
  if (tools && actions && simulate && list) {
    tools.append(actions);
    const attach = () => {
      const selected = list.querySelector<HTMLElement>('.navigation-route-option[aria-pressed="true"]:enabled');
      if (!selected || actions.hidden) {
        if (simulate.parentElement !== actions) actions.append(simulate);
        return;
      }
      if (selected.parentElement?.classList.contains('chosen-drive')) return;
      const row = document.createElement('div');
      row.className = 'chosen-drive';
      selected.before(row);
      row.append(selected, simulate);
    };
    const observer = new MutationObserver(attach);
    observer.observe(list, {childList: true});
    observer.observe(actions, {attributes: true, attributeFilter: ['hidden']});
    attach();
  }

  // Native 3-stop CSS scroll-snap tray (peek / half / full) in portrait phone mode.
  const routeTray = document.createElement('div');
  routeTray.className = 'ios-route-tray';
  const peekGap = document.createElement('div');
  peekGap.className = 'ios-route-peek-gap';
  const halfGap = document.createElement('div');
  halfGap.className = 'ios-route-half-gap';
  panel.before(routeTray);
  routeTray.append(peekGap, halfGap, panel);

  const stops = () => {
    if (!bottomSheet.matches) return [0];
    const max = Math.max(0, routeTray.scrollHeight - routeTray.clientHeight);
    const half = Math.min(max, peekGap.offsetHeight);
    return [0, half, max];
  };

  let level = 1;
  const syncStopState = (next: number) => {
    level = Math.max(0, Math.min(2, next));
    title.setAttribute('aria-expanded', String(level > 0));
    if (level === 0 && fields.contains(document.activeElement)) {
      (document.activeElement as HTMLElement).blur();
    }
  };
  const goTo = (next: number, instant = false) => {
    syncStopState(next);
    if (!bottomSheet.matches || panel.hidden) return;
    const listStops = stops();
    routeTray.scrollTo({
      top: listStops[level] ?? 0,
      behavior: instant || reduced.matches ? 'instant' : 'smooth',
    });
  };

  routeTray.addEventListener('scroll', () => {
    if (!bottomSheet.matches || panel.hidden) return;
    const listStops = stops();
    let best = level, dist = Infinity;
    listStops.forEach((pos, idx) => {
      const d = Math.abs(routeTray.scrollTop - pos);
      if (d < dist) { dist = d; best = idx; }
    });
    if (dist <= 6) syncStopState(best);
  }, {passive: true});

  wireSnapHandle(
    routeTray,
    title,
    stops,
    () => level,
    idx => goTo(idx),
    () => goTo(level === 2 ? 1 : level + 1),
    () => false,
  );

  panel.addEventListener('scroll', () => panel.classList.toggle('scrolled', panel.scrollTop > 3), {passive: true});
  fields.addEventListener('focusin', () => { if (level === 0) goTo(1); });
  new MutationObserver(() => {
    if (!panel.hidden) requestAnimationFrame(() => goTo(1, true));
  }).observe(panel, {attributes: true, attributeFilter: ['hidden']});
  bottomSheet.addEventListener('change', () => {
    if (!panel.hidden && bottomSheet.matches) requestAnimationFrame(() => goTo(level, true));
  });
  panel.addEventListener('click', e => {
    const target = e.target as Element;
    if (target.closest('.navigation-open-details,.navigation-steps summary')
      || target.closest('.navigation-tools button[aria-expanded="true"]')) goTo(2);
  });
  panel.addEventListener('focusin', e => {
    const target = e.target as Node;
    if (level === 0 && !heading.contains(target) && !modes.contains(target)) goTo(1);
  });
  nav.addEventListener('click', e => {
    if ((e.target as Element).closest('[data-navigation-key="fit"]') && level === 2) goTo(1);
  }, true);
  list?.addEventListener('click', e => {
    if (!(e.target as Element).closest('.navigation-route-card')) return;
    requestAnimationFrame(() => {
      panel.querySelector<HTMLButtonElement>('[data-navigation-key="fit"]:not([hidden])')?.click();
    });
  });
}

export function installIosMaps(
  root: HTMLElement,
  compass: HTMLButtonElement,
  settings: HTMLButtonElement,
  onLayoutChange: () => void,
): IosMapsController {
  document.documentElement.classList.add('ios');
  const search = root.querySelector<HTMLElement>('#preview-search-row .preview-search')!;
  const input = search.querySelector<HTMLInputElement>('input')!;
  const searchIcon = search.querySelector<SVGSVGElement>(':scope > svg')!;
  const results = search.querySelector<HTMLElement>('#preview-search-results')!;
  const status = search.querySelector<HTMLElement>('.preview-search-status')!;
  const categories = search.querySelector<HTMLElement>('.map-categories')!;
  const layers = root.querySelector<HTMLElement>('#preview-layers');
  const layerToggle = layers?.querySelector<HTMLButtonElement>(':scope > button') ?? null;
  const nav = root.querySelector<HTMLElement>('.navigation-control');
  const routeTrigger = nav?.querySelector<HTMLButtonElement>('button[data-navigation-key="title"]') ?? null;

  let city = readInitialCity();
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const bottomSheet = matchMedia('(orientation: portrait) and (max-width: 739px)');

  const grab = document.createElement('button');
  grab.type = 'button';
  grab.className = 'ios-grab';
  grab.setAttribute('aria-expanded', 'false');

  const searchField = document.createElement('div');
  searchField.className = 'ios-search-field';
  searchField.append(searchIcon, input);

  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'ios-close';
  close.append(controlIcon('x'));

  const searchBar = document.createElement('div');
  searchBar.className = 'ios-search-bar';
  searchBar.append(searchField, close);

  const heading = document.createElement('div');
  heading.className = 'ios-heading';
  const cityEl = document.createElement('strong');
  cityEl.className = 'ios-city';
  cityEl.textContent = city;
  heading.append(cityEl);

  const body = document.createElement('div');
  body.className = 'ios-sheet-body';
  body.inert = true;
  body.append(heading);

  const routeBtn = routeTrigger;
  if (routeBtn && nav) {
    routeBtn.classList.add('ios-route');
    searchBar.append(routeBtn);
    setupRouteSheet(nav, bottomSheet, reduced);
  }
  body.append(categories, results, status);
  search.append(grab, searchBar, body);

  // Unified right-side Apple Maps tool pill: North (with N) + Layers/3D + Settings.
  const tools = document.createElement('div');
  tools.className = 'ios-tools';
  tools.append(compass);
  if (layerToggle && layers) {
    layerToggle.classList.add('ios-layers');
    const syncLayers = () => { layerToggle.hidden = layers.hidden; };
    new MutationObserver(syncLayers).observe(layers, {attributes: true, attributeFilter: ['hidden']});
    syncLayers();
    tools.append(layerToggle);
  }
  settings.classList.add('ios-settings');
  tools.append(settings);
  root.append(tools);

  const feedback = document.createElement('output');
  feedback.className = 'ios-feedback';
  const feedbackPopover = typeof feedback.showPopover === 'function';
  if (feedbackPopover) feedback.popover = 'manual';
  else feedback.hidden = true;
  document.body.append(feedback);
  let feedbackTimer = 0;
  compass.addEventListener('click', () => {
    feedback.textContent = i18n.t('simulation_north');
    if (feedbackPopover) {
      if (!feedback.matches(':popover-open')) feedback.showPopover();
    } else {
      feedback.hidden = false;
    }
    window.clearTimeout(feedbackTimer);
    feedbackTimer = window.setTimeout(() => {
      if (feedbackPopover) {
        if (feedback.matches(':popover-open')) feedback.hidePopover();
      } else {
        feedback.hidden = true;
      }
    }, 1200);
  });

  const tray = document.createElement('div');
  tray.className = 'ios-tray';
  search.before(tray);
  tray.append(search);

  const maxTrayScroll = () => Math.max(0, tray.scrollHeight - tray.clientHeight);
  // Portrait: index 0 (collapsed) = top 0, index 1 (expanded) = maxScroll.
  // Landscape/iPad: index 0 (collapsed) = maxScroll (body tucked behind sticky bar), index 1 (expanded) = top 0.
  const searchStops = () => {
    const max = maxTrayScroll();
    return max < 8 ? [0] : (bottomSheet.matches ? [0, max] : [max, 0]);
  };

  const syncRoutePlacement = () => {
    if (!routeBtn) return;
    const expanded = search.classList.contains('raised');
    const showing = search.classList.contains('showing');
    if (expanded && !showing) {
      if (routeBtn.parentElement !== body) heading.after(routeBtn);
    } else if (routeBtn.parentElement !== searchBar) {
      searchBar.append(routeBtn);
    }
  };

  function setExpanded(open: boolean, escaped = false): void {
    const changed = open !== search.classList.contains('raised');
    search.classList.toggle('raised', open);
    body.inert = !open;
    grab.setAttribute('aria-expanded', String(open));
    syncRoutePlacement();
    if (changed && !open) {
      input.value = '';
      if (!escaped) input.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
      input.blur();
      if (!bottomSheet.matches) tray.scrollTop = maxTrayScroll();
    }
    onLayoutChange();
  }

  function setOpen(open: boolean, escaped = false, instant = false): void {
    const immediate = instant || reduced.matches || document.activeElement === input || maxTrayScroll() < 8;
    if (open || immediate) {
      setExpanded(open, escaped);
    } else if (escaped) {
      input.value = '';
      input.blur();
    }
    const stops = searchStops();
    const target = stops.length > 1 ? stops[open ? 1 : 0] : 0;
    tray.scrollTo({
      top: target,
      behavior: immediate ? 'instant' : 'smooth',
    });
  }

  close.onclick = e => { e.stopPropagation(); setOpen(false); };

  tray.addEventListener('scroll', () => {
    const max = maxTrayScroll();
    if (max < 8) return;
    if (bottomSheet.matches) {
      search.classList.toggle('peeking', tray.scrollTop > 2);
      if (tray.scrollTop <= 2) setExpanded(false);
      else if (tray.scrollTop >= max - 2) setExpanded(true);
    } else {
      if (tray.scrollTop <= 2) setExpanded(true);
      else if (tray.scrollTop >= max - 2) setExpanded(false);
    }
  }, {passive: true});

  // Keep landscape card cleanly collapsed when POI categories or viewport size change asynchronously.
  new ResizeObserver(() => {
    if (!bottomSheet.matches && !search.classList.contains('raised')) {
      tray.scrollTop = maxTrayScroll();
    }
  }).observe(body);
  new ResizeObserver(() => {
    if (!bottomSheet.matches && !search.classList.contains('raised')) {
      tray.scrollTop = maxTrayScroll();
    }
  }).observe(tray);

  bottomSheet.addEventListener('change', () => {
    requestAnimationFrame(() => setOpen(search.classList.contains('raised'), false, true));
  });

  wireSnapHandle(
    tray,
    grab,
    searchStops,
    () => (search.classList.contains('raised') ? 1 : 0),
    idx => setOpen(idx > 0),
    () => setOpen(!search.classList.contains('raised')),
    () => !bottomSheet.matches,
  );

  // Initialize starting scroll snap position (important in landscape where collapsed = bottom of scroll range).
  requestAnimationFrame(() => setOpen(false, false, true));

  const translate = () => {
    input.placeholder = city ? (i18n.language.toLowerCase().startsWith('zh') ? `搜索${city}` : `Search ${city}`) : i18n.t('search_search');
    close.setAttribute('aria-label', i18n.t('controls_close'));
    grab.setAttribute('aria-label', i18n.t('search_search'));
    settings.title = i18n.t('map_settings');
    compass.title = i18n.t('map_north');
  };
  translate();
  i18n.on('languageChanged', translate);

  input.setAttribute('enterkeyhint', 'search');
  input.addEventListener('focus', () => setOpen(true));
  input.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !e.isComposing && search.classList.contains('raised')) setOpen(false, true);
  });

  const syncShowing = () => {
    search.classList.toggle('showing', !results.hidden || !status.hidden);
    syncRoutePlacement();
    onLayoutChange();
  };
  const showingObserver = new MutationObserver(syncShowing);
  showingObserver.observe(results, {attributes: true, attributeFilter: ['hidden']});
  showingObserver.observe(status, {attributes: true, attributeFilter: ['hidden']});
  syncShowing();

  document.addEventListener('pointerdown', e => {
    if ((e.target as Element).closest('.maplibregl-canvas') && search.classList.contains('raised')) setOpen(false);
  }, true);

  return {
    collapseSearch() {
      if (!search.classList.contains('raised')) return false;
      setOpen(false);
      return true;
    },
    setCity(name: string) {
      city = name.trim();
      cityEl.textContent = city;
      translate();
    },
  };
}
