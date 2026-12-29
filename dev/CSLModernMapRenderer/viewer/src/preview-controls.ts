// 桌面与离线地图共用的搜索、快捷图层和操作说明。
import {optionCards} from './map-cards';
import {i18n} from './i18n';
import {controlIcon, setButtonContent, type ControlIcon} from './control-icons';
import type {NavigationControl} from './routing/ui';
import {SearchMap, placeIcon} from './search-map';
import {renderPlace} from './place-details';
import {TransitDetails} from './transit-details';
import {transitModeOptions} from './transit-mode-options';
import {categoryGroups, placeCategories, placeContext, searchSourceKeys, searchCandidates, searchGroups, type Candidate, type SearchFeature as Feature,
  type SearchSources as Sources, type SearchGroup} from './preview-search';
import metroLineIcon from '../../../../assets/cn_icons/line/mi-subway-station.png?inline';
import parkLineIcon from '../../../../assets/cn_icons/line/mi-park.png?inline';
import hospitalLineIcon from '../../../../assets/cn_icons/line/mi-hospital.png?inline';
import schoolLineIcon from '../../../../assets/cn_icons/line/mi-school.png?inline';
import universityLineIcon from '../../../../assets/cn_icons/line/mi-university.png?inline';
import shopLineIcon from '../../../../assets/cn_icons/line/mi-shopping-mall.png?inline';
import airportLineIcon from '../../../../assets/cn_icons/line/mi-airport.png?inline';
import trainLineIcon from '../../../../assets/cn_icons/line/mi-train-station.png?inline';
import hotelLineIcon from '../../../../assets/cn_icons/line/mi-lodging.png?inline';
import './preview-controls.css';

type TextKey = 'search' | 'searchHelp' | 'empty' | 'building' | 'road' | 'area' | 'layers' | 'fit' | 'help'
  | 'title' | 'move' | 'moveHelp' | 'view' | 'viewHelp' | 'find' | 'findHelp' | 'navigate' | 'navigateHelp'
  | 'gotIt' | 'satellite' | 'terrain' | 'built_area' | 'forest' | 'water' | 'railway' | 'traffic' | 'metro' | 'transit'
  | 'poi' | 'label' | 'poi_text' | 'road_text' | 'district_text' | 'district' | 'zone' | 'watermark' | 'poi_area' | 'natural_landscape' | 'baseMap'
  | 'transportFacilities' | 'labelsOther' | 'layerPresets' | 'advancedLayers' | 'exportDefaults' | 'standardMap'
  | 'close' | 'zoomIn' | 'zoomOut' | 'collapse' | 'expand'
  | 'searchRoutes' | 'actions' | 'rotateCounterclockwise' | 'rotateClockwise';
type EdgeGroup = 'search' | 'layers' | 'view';
function text(key: TextKey): string {
  if (['search', 'searchHelp', 'empty', 'findHelp'].includes(key)) return i18n.t(`search_${key}`);
  return i18n.t(`controls_${key}`);
}
import {openPreviewPanel, type PreviewPanel} from './map-controls';
export {text as previewControlText};

type LayerGroup = {title: TextKey; items: Array<[TextKey, ControlIcon]>};
const commonLayers: LayerGroup[] = [
  {title: 'transportFacilities', items: [['metro', 'train'], ['transit', 'train']]},
];
const moreLayers: LayerGroup[] = [
  {title: 'baseMap', items: [['satellite', 'map'], ['terrain', 'mountain'], ['built_area', 'building-community'], ['forest', 'trees'],
    ['water', 'droplet'], ['road', 'road'], ['building', 'building'], ['natural_landscape', 'mountain'], ['railway', 'track']]},
  {title: 'transportFacilities', items: [['traffic', 'traffic-lights'], ['poi_area', 'border-outer']]},
  {title: 'labelsOther', items: [['label', 'typography'], ['road_text', 'road'], ['district_text', 'border-outer'],
    ['poi', 'map-pin'], ['poi_text', 'typography'],
    ['district', 'border-outer'], ['zone', 'border-all'], ['watermark', 'copyright']]},
];

const layerPresets = {standard: 'standardMap', traffic: 'traffic', transit: 'metro', satellite: 'satellite', default: 'exportDefaults'} as const;
export type LayerPreset = keyof typeof layerPresets;

export function mapSwitch(icon: ControlIcon, onChange: (checked: boolean) => void) {
  const row = document.createElement('label');
  const label = document.createElement('span');
  const input = document.createElement('input');
  row.className = 'preview-layer-row';
  input.type = 'checkbox';
  input.setAttribute('switch', '');
  input.setAttribute('role', 'switch');
  input.className = 'preview-layer-switch';
  input.onchange = () => onChange(input.checked);
  row.append(controlIcon(icon), label, input);
  return {row, label, input};
}

function menuCommand(key: string, icon: ControlIcon, run: () => void) {
  const menu = document.createElement('button');
  menu.type = 'button';
  menu.dataset.command = menu.dataset.menuKey = key;
  menu.onclick = run;
  menu.append(controlIcon(icon));
  return menu;
}

// One action owns both presentations, including the disabled state.
function viewCommand(key: string, icon: ControlIcon, run: () => void) {
  const toolbar = document.createElement('button');
  const menu = menuCommand(key, icon, run);
  toolbar.type = 'button';
  toolbar.className = 'map-toolbar-button';
  toolbar.dataset.command = key;
  toolbar.onclick = run;
  return {
    toolbar, menu,
    translate() {
      const label = i18n.t(key);
      setButtonContent(toolbar, label, icon);
      toolbar.title = label;
    },
    enable(value: boolean) { toolbar.disabled = menu.disabled = !value; },
  };
}

const categoryLineIcons: Record<string, string> = {
  navigation_placeMode_metro: metroLineIcon,
  map_park: parkLineIcon,
  map_health: hospitalLineIcon,
  map_school: schoolLineIcon,
  map_university: universityLineIcon,
  map_shop: shopLineIcon,
  map_plane: airportLineIcon,
  navigation_placeMode_train: trainLineIcon,
  map_hotel: hotelLineIcon,
};

const lineIconMasks = new Map<string, Promise<string>>();

function loadLineIconMask(src: string): Promise<string> {
  let cached = lineIconMasks.get(src);
  if (cached) return cached;
  cached = new Promise<string>(resolve => {
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = img.naturalWidth || 96;
      canvas.height = img.naturalHeight || 96;
      const ctx = canvas.getContext('2d');
      if (!ctx) { resolve(src); return; }
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const data = image.data;
      // Extract the filled white silhouette glyph from CMM's white-fill + black-stroke line icon
      // into a pure-alpha mask so CSS background-color fills the glyph cleanly across light, dark, and selected states.
      for (let i = 0; i < data.length; i += 4) {
        const a = data[i + 3];
        if (!a) continue;
        const luma = (data[i] + data[i + 1] + data[i + 2]) / 765;
        data[i] = data[i + 1] = data[i + 2] = 255;
        data[i + 3] = Math.round(a * luma);
      }
      ctx.putImageData(image, 0, 0);
      resolve(canvas.toDataURL('image/png'));
    };
    img.onerror = () => resolve(src);
    img.src = src;
  });
  lineIconMasks.set(src, cached);
  return cached;
}

function categoryIcon(key: string, fallback: ControlIcon): HTMLElement | SVGSVGElement {
  const src = categoryLineIcons[key];
  if (!src) return controlIcon(fallback);
  const el = document.createElement('span');
  el.className = 'map-category-icon';
  el.setAttribute('aria-hidden', 'true');
  void loadLineIconMask(src).then(maskUrl => {
    const value = `url("${maskUrl}")`;
    el.style.maskImage = value;
    (el.style as CSSStyleDeclaration & {webkitMaskImage?: string}).webkitMaskImage = value;
  });
  return el;
}

export class PreviewControls {
  private readonly categories = document.createElement('div');
  private readonly place = document.createElement('section');
  private currentPlace?: {item: Candidate; edit?: () => void};
  private releasePlace?: () => void;
  private previous?: {query: string; scroll: number};
  private matches: Candidate[] = [];
  private readonly transitDetails: TransitDetails;
  private readonly root = document.createElement('section');
  private readonly top = document.createElement('div');
  private readonly input = document.createElement('input');
  private readonly results = document.createElement('div');
  private readonly searchStatus = document.createElement('div');
  private readonly layers = document.createElement('div');
  private readonly layerPanel = document.createElement('div');
  private readonly layerToggle = document.createElement('button');
  private readonly layerClose = document.createElement('button');
  private readonly layerTitle = document.createElement('h2');
  private readonly layerHome = document.createElement('div');
  private readonly advancedLayers = document.createElement('div');
  private readonly moreButton = document.createElement('button');
  private readonly layerBack = document.createElement('button');
  private readonly presetTitle = document.createElement('h3');
  private readonly viewTitle = document.createElement('h3');
  private readonly presetButtons = new Map<LayerPreset, HTMLInputElement>();
  private placeViewOptions?: () => void;
  private readonly transitModes = document.createElement('details');
  private readonly transitModesTitle = document.createElement('summary');
  private readonly transitModeList = document.createElement('div');
  private readonly sections: Array<{section: HTMLElement; heading: HTMLElement; key: TextKey}> = [];
  private readonly abort = new AbortController();
  private readonly right = document.createElement('div');
  private readonly collapseToggle = document.createElement('button');
  private readonly edgeTabs = new Map<EdgeGroup, HTMLButtonElement>();
  private controlsCollapsed = false;
  private openGroup: EdgeGroup | null = null;
  readonly actions;
  private readonly rotationButtons: Array<{button: HTMLButtonElement; caption: HTMLSpanElement; key: TextKey}> = [];
  private readonly dialog = document.createElement('dialog');
  private readonly confirm = document.createElement('button');
  private readonly title = document.createElement('h2');
  private readonly guideRows: Array<{title: HTMLElement; description: HTMLElement; key: TextKey; help: TextKey}> = [];
  private readonly checks = new Map<string, {label: HTMLElement; input: HTMLInputElement}>();
  private candidates: Candidate[] = [];
  private sources: Sources = {};
  private groups: SearchGroup[] = [];
  private rows: Array<{element: HTMLElement; activate: () => void; parent?: HTMLElement}> = [];
  private collapsed = new Set<string>();
  private limits = new Map<string, number>();
  private icons = new Map<string, ImageData>();
  private selected = -1;
  private guideAutomatic = false;
  private guideOpener: HTMLElement | null = null;
  private acknowledged = false;
  private readonly languageChanged = () => this.translate();

  constructor(private readonly navigation: NavigationControl,
    private readonly searchMap: SearchMap,
    private readonly loadPlaces: () => void,
    private readonly locate: (feature: Feature) => void,
    private readonly requestLayer: (layer: string, visible: boolean) => void,
    private readonly setMapTransitMode: (mode: string, visible: boolean) => void,
    fitKey: 'map_home' | 'controls_fit', fitMap: () => void,
    zoomMap: (delta: number) => void,
    private readonly guideEvent: (type: string) => void,
    private readonly focusMap: () => void,
    private readonly showLayers: boolean,
    highlightTransit: (feature: Feature | null) => void,
    rotateMap?: (delta: number) => void,
    private readonly applyLayerPreset?: (preset: LayerPreset) => void) {
    this.root.className = 'preview-controls'; this.root.hidden = true;
    this.top.className = 'preview-search-row';
    const search = document.createElement('div'); search.className = 'preview-search';
    this.input.type = 'search'; this.input.autocomplete = 'off'; this.input.setAttribute('role', 'combobox');
    this.input.setAttribute('aria-autocomplete', 'list'); this.input.setAttribute('aria-controls', 'preview-search-results');
    this.input.setAttribute('aria-haspopup', 'tree');
    this.input.setAttribute('aria-describedby', 'preview-search-help');
    this.results.id = 'preview-search-results'; this.results.className = 'preview-search-results';
    this.results.setAttribute('role', 'tree'); this.results.hidden = true;
    this.searchStatus.className = 'preview-search-status'; this.searchStatus.setAttribute('role', 'status');
    this.searchStatus.hidden = true;
    const hint = document.createElement('span'); hint.id = 'preview-search-help'; hint.className = 'preview-sr-only';
    this.transitDetails = new TransitDetails(navigation, highlightTransit);
    search.append(controlIcon('search'), this.input, hint, this.results, this.searchStatus);
    this.categories.className = 'map-categories';
    this.categories.setAttribute('role', 'group');
    search.append(this.categories);
    this.place.className = 'preview-transit-details preview-place-details';
    this.place.hidden = true;
    searchMap.onChoose = item => this.choose(item);
    searchMap.onHover = index => this.hover(index);
    this.top.append(search, this.transitDetails.panel, this.place);
    this.root.addEventListener('previewpanelopen', event => {
      const panel = (event as CustomEvent<PreviewPanel>).detail;
      if (panel !== 'layers') this.closeLayers();
      if (panel !== 'search' || this.previous || this.showingPlace) this.closeSearch();
      if (panel !== 'transit') this.transitDetails.close();
    });
    navigation.mount(this.top, () => {
      openPreviewPanel(this.root, 'navigation');
      if (this.controlsCollapsed && this.openGroup !== 'search') this.setOpenGroup('search', false);
    });
    if (rotateMap) {
      const rotation = document.createElement('div'); rotation.className = 'preview-rotation';
      rotation.id = 'preview-rotation';
      for (const [key, glyph, delta] of [['rotateCounterclockwise', '↺', -90], ['rotateClockwise', '↻', 90]] as const) {
        const button = document.createElement('button'), caption = document.createElement('span');
        const icon = document.createElement('span'); icon.className = 'preview-rotation-icon';
        icon.textContent = glyph; icon.setAttribute('aria-hidden', 'true');
        button.type = 'button'; button.disabled = true;
        button.onclick = () => rotateMap(delta);
        button.append(icon, caption); rotation.append(button);
        this.rotationButtons.push({button, caption, key});
      }
      this.root.append(rotation);
    }
    this.input.addEventListener('input', event => {
      if (!(event as InputEvent).isComposing) { navigation.hidePanel(); this.search(); }
    });
    this.input.addEventListener('compositionend', () => this.search());
    this.input.addEventListener('focus', () => { this.loadPlaces(); openPreviewPanel(this.root, 'search'); navigation.hidePanel(); this.search(); });
    this.results.onmousedown = event => event.preventDefault();
    this.input.addEventListener('keydown', event => {
      if (event.isComposing) return;
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); this.input.blur(); this.closeSearch(); }
      else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault(); if (!this.rows.length) return;
        const down = event.key === 'ArrowDown';
        this.selected = this.selected < 0 ? (down ? 0 : this.rows.length - 1)
          : (this.selected + (down ? 1 : -1) + this.rows.length) % this.rows.length;
        this.updateSelected();
      } else if ((event.key === 'ArrowLeft' || event.key === 'ArrowRight') && this.selected >= 0) {
        const row = this.rows[this.selected], expanded = row.element.getAttribute('aria-expanded');
        event.preventDefault();
        if (expanded === (event.key === 'ArrowLeft' ? 'true' : 'false')) row.activate();
        else if (event.key === 'ArrowLeft' && row.parent) {
          this.selected = this.rows.findIndex(item => item.element === row.parent); this.updateSelected();
        } else if (event.key === 'ArrowRight' && expanded === 'true') {
          this.selected++; this.updateSelected();
        }
      } else if (event.key === 'Enter' && this.rows.length) {
        event.preventDefault();
        if (this.selected >= 0) this.rows[this.selected].activate();
        else { this.input.blur(); this.searchMap.fit(); }
      }
    });
    this.layers.className = 'preview-layers'; this.layerPanel.className = 'preview-layer-panel';
    this.layers.hidden = !showLayers;
    this.layerPanel.id = 'preview-layer-panel'; this.layerPanel.hidden = true;
    this.layerPanel.setAttribute('role', 'region'); this.layerTitle.id = 'preview-layer-title';
    this.layerPanel.setAttribute('aria-labelledby', this.layerTitle.id);
    const layerHeading = document.createElement('div'); layerHeading.className = 'preview-layer-heading';
    this.layerClose.type = 'button'; this.layerClose.onclick = () => this.closeLayers(true);
    this.layerBack.type = this.moreButton.type = 'button';
    this.layerBack.className = 'preview-layer-back';
    this.moreButton.className = 'preview-layer-more';
    this.layerBack.onclick = () => this.showMore(false);
    this.moreButton.onclick = () => this.showMore(true);
    this.advancedLayers.id = 'preview-layer-advanced';
    this.moreButton.setAttribute('aria-controls', this.advancedLayers.id);
    this.layerBack.hidden = this.advancedLayers.hidden = true;
    layerHeading.append(this.layerBack, this.layerTitle, this.layerClose);
    this.layerPanel.append(layerHeading, this.layerHome, this.advancedLayers);
    this.layerToggle.type = 'button'; this.layerToggle.setAttribute('aria-controls', this.layerPanel.id);
    this.layerToggle.setAttribute('aria-expanded', 'false');
    this.layerToggle.onclick = () => {
      if (this.layerPanel.hidden) this.openLayers();
      else this.closeLayers();
    };
    document.addEventListener('pointerup', event => {
      if (!this.layerPanel.hidden && !this.layers.contains(event.target as Node)) this.closeLayers();
      if (!this.searchStatus.hidden && !search.contains(event.target as Node)) this.closeSearch();
      // 按下地图可能开始平移，保持正在查看的线路或路线可见。
      if (this.controlsCollapsed && this.openGroup && !navigation.isOpen && this.transitDetails.panel.hidden && !this.showingPlace && this.results.hidden
        && (event.target as Element).classList.contains('maplibregl-canvas')) this.setOpenGroup(null);
    }, {signal: this.abort.signal});
    if (this.applyLayerPreset) {
      this.presetTitle.id = 'preview-layer-presets';
      const cards = optionCards('preset', Object.keys(layerPresets), 'default',
        key => this.applyLayerPreset!(key as LayerPreset));
      cards.setAttribute('aria-labelledby', this.presetTitle.id);
      for (const input of cards.querySelectorAll('input')) {
        input.dataset.layerPreset = input.value;
        this.presetButtons.set(input.value as LayerPreset, input);
      }
      this.layerHome.append(this.presetTitle, cards);
    }
    this.layerHome.append(this.viewTitle);
    this.appendLayerGroups(this.layerHome, commonLayers, 'common-');
    this.transitModes.className = 'preview-map-transit-modes';
    this.transitModes.hidden = true;
    this.transitModes.append(this.transitModesTitle, this.transitModeList);
    this.layerHome.append(this.transitModes, this.moreButton);
    this.appendLayerGroups(this.advancedLayers, moreLayers, 'advanced-');
    this.layers.append(this.layerPanel, this.layerToggle);
    this.right.className = 'maplibregl-ctrl preview-view-actions';
    const actions = this.actions = {
      fit: menuCommand(fitKey, 'zoom-scan', fitMap),
      zoomIn: viewCommand('controls_zoomIn', 'zoom-in', () => zoomMap(1)),
      zoomOut: viewCommand('controls_zoomOut', 'zoom-out', () => zoomMap(-1)),
      help: viewCommand('controls_help', 'help', () => this.showGuide(false)),
    };
    const showZoomButtons = new URLSearchParams(location.search).get('zoomButtons') !== '0';
    document.documentElement.toggleAttribute('data-map-zoom-menu', !showZoomButtons);
    if (showZoomButtons) {
      const zoom = document.createElement('div');
      zoom.className = 'preview-map-zoom';
      zoom.append(actions.zoomIn.toolbar, actions.zoomOut.toolbar); this.right.append(zoom);
    }
    this.right.append(actions.help.toolbar);
    this.top.id = 'preview-search-row'; this.layers.id = 'preview-layers'; this.right.id = 'preview-view-actions';
    for (const [group, target] of [['search', this.top], ['layers', this.layers], ['view', this.right]] as const) {
      const tab = document.createElement('button'); tab.type = 'button';
      tab.hidden = group === 'layers' && !showLayers;
      tab.className = `preview-edge-tab preview-edge-${group}`;
      tab.setAttribute('aria-controls', group === 'view' && rotateMap ? target.id + ' preview-rotation' : target.id);
      tab.setAttribute('aria-expanded', 'false');
      tab.onclick = () => this.setOpenGroup(this.openGroup === group ? null : group);
      this.edgeTabs.set(group, tab);
      (group === 'view' ? this.right : this.root).append(tab);
    }
    this.collapseToggle.type = 'button'; this.collapseToggle.className = 'preview-collapse-toggle';
    this.collapseToggle.classList.add('map-toolbar-button');
    this.collapseToggle.onclick = () => {
      this.controlsCollapsed = !this.controlsCollapsed;
      document.documentElement.classList.toggle('preview-controls-collapsed', this.controlsCollapsed);
      this.setOpenGroup(null); this.translateCollapse();
    };
    this.right.append(this.collapseToggle);
    this.dialog.className = 'preview-guide'; this.dialog.setAttribute('aria-labelledby', 'preview-guide-title');
    this.dialog.setAttribute('aria-describedby', 'preview-guide-content');
    this.title.id = 'preview-guide-title'; const content = document.createElement('div');
    content.className = 'preview-guide-content'; content.id = 'preview-guide-content'; content.append(this.title);
    for (const [key, help] of [['move', 'moveHelp'], ['view', 'viewHelp'], ['find', 'findHelp'], ['navigate', 'navigateHelp']] as const) {
      const row = document.createElement('div'), title = document.createElement('div'), description = document.createElement('div');
      row.className = 'preview-guide-row'; title.className = 'preview-guide-row-title'; description.className = 'preview-guide-description';
      row.append(title, description); content.append(row); this.guideRows.push({title, description, key, help});
    }
    const footer = document.createElement('div'); footer.className = 'preview-guide-footer';
    this.confirm.type = 'button'; this.confirm.className = 'preview-guide-confirm'; this.confirm.autofocus = true;
    this.confirm.onclick = () => { this.acknowledged = true; this.dialog.close(); };
    footer.append(this.confirm); this.dialog.append(content, footer);
    this.dialog.addEventListener('close', () => {
      if (this.acknowledged) this.guideEvent('mapInteractionGuideAcknowledged');
      this.guideEvent('mapInteractionGuideClosed');
      if (this.guideAutomatic || !this.guideOpener?.getClientRects().length) this.focusMap();
      else this.guideOpener.focus();
    });
    this.dialog.addEventListener('keydown', event => event.stopPropagation());
    this.root.append(this.top, this.layers); document.body.append(this.root, this.dialog);
    document.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (!this.layerPanel.hidden) this.backLayers();
      else if (this.showingPlace) this.backPlace();
      else if (!this.transitDetails.panel.hidden) this.transitDetails.back(false);
      else if (!this.results.hidden || !this.searchStatus.hidden) this.closeSearch();
      else return;
      event.preventDefault(); event.stopPropagation();
    }, {signal: this.abort.signal});
    this.translate(); i18n.on('languageChanged', this.languageChanged);
  }

  private appendLayerGroups(parent: HTMLElement, groups: LayerGroup[], idPrefix = ''): void {
    for (const group of groups) {
      const section = document.createElement('section'), heading = document.createElement('h3');
      section.className = 'preview-layer-group'; heading.id = `preview-layer-${idPrefix}${group.title}`;
      section.setAttribute('aria-labelledby', heading.id); section.append(heading); parent.append(section);
      this.sections.push({section, heading, key: group.title});
      for (const [key, icon] of group.items) {
        const {row, label, input} = mapSwitch(icon, checked => this.requestLayer(key, checked));
        input.dataset.layer = key;
        section.append(row); this.checks.set(key, {label, input});
      }
    }
  }

  installViewOptions(menu: HTMLElement, views: HTMLElement, trees: HTMLElement): void {
    // Native hosts expose layer controls only in immersive mode.
    const baseGroup = this.advancedLayers.querySelector<HTMLElement>('.preview-layer-group');
    this.placeViewOptions = () => {
      this.viewTitle.hidden = this.layers.hidden;
      if (this.layers.hidden) menu.prepend(views, trees);
      else {
        this.viewTitle.after(views);
        (baseGroup ?? this.advancedLayers).append(trees);
      }
    };
    this.placeViewOptions();
  }

  private showMore(more: boolean): void {
    this.layerHome.hidden = more;
    this.layerBack.hidden = this.advancedLayers.hidden = !more;
    this.layerTitle.textContent = text(more ? 'advancedLayers' : 'layers');
    this.layerPanel.scrollTop = 0;
    (more ? this.layerBack : this.moreButton).focus();
  }

  private backLayers(): void {
    if (this.layerHome.hidden) this.showMore(false);
    else this.closeLayers(true);
  }

  openLayers(opener = this.layerToggle): void {
    if (this.controlsCollapsed) this.setOpenGroup('layers');
    else this.showLayerPanel();
    this.layerOpener = opener;
    this.layerClose.focus();
  }

  private showLayerPanel(): void {
    if (this.layerHome.hidden) this.showMore(false);
    this.layerPanel.hidden = false;
    this.layerPanel.scrollTop = 0;
    this.layerToggle.setAttribute('aria-expanded', 'true');
    openPreviewPanel(this.root, 'layers');
  }

  readonly viewControl = {
    onAdd: (): HTMLElement => this.right,
    onRemove: (): void => this.right.remove(),
  };

  private indexedInputs?: Sources[string][];
  private deferredSearch?: () => Sources;

  deferSearch(sources: () => Sources): void {
    this.indexedInputs = undefined;
    this.categories.replaceChildren();
    this.deferredSearch = sources;
    if (this.previous || this.showingPlace) this.closeSearch();
    if ((!this.results.hidden || this.input === document.activeElement) && this.input.value) this.search();
  }

  rebuild(sources: Sources, preserveSearch = false): void {
    this.deferredSearch = undefined;
    if (!preserveSearch) { this.closeSearch(); this.input.value = ''; }
    this.sources = sources; this.root.hidden = false;
    // The scene updates individual source references in place as resources arrive.
    const inputs = searchSourceKeys.map(key => sources[key]);
    const indexed = this.indexedInputs;
    if (indexed && inputs.every((input, i) => input === indexed[i])) return;
    this.candidates = searchCandidates(sources);
    if (this.currentPlace) {
      const item = this.currentPlace.item;
      this.currentPlace.item = this.candidates.find(candidate => candidate.key === item.key) ?? item;
      this.renderCurrentPlace();
    }
    this.renderCategories();
    this.indexedInputs = inputs;
    this.navigation.setSearchCandidates(this.candidates, this.locate);
    if (preserveSearch && !this.categories.querySelector('[aria-pressed=true]') && (!this.results.hidden || !this.searchStatus.hidden)) {
      this.groups = searchGroups(this.candidates, this.input.value);
      this.showResults();
    }
  }

  inspectTransit(props?: Feature['properties'], back?: () => void): boolean {
    const lines = this.sources.transit?.features ?? [];
    const stations = this.sources.stations?.features ?? [];
    let feature: Feature | undefined;
    if (props?.geometryRole === 'transit-line')
      feature = lines.find(line => String(line.properties.lineId) === String(props.lineId));
    else if (props?.stationId != null)
      feature = stations.find(station => String(station.properties.stationId) === String(props.stationId));
    else if (props?.sourceKind === 'stop')
      feature = stations.find(station => station.properties.memberStopIds?.some((id: unknown) => String(id) === String(props.sourceId)));
    if (!feature) { this.closeInspection(); return false; }
    if (!back) openPreviewPanel(this.root, 'transit');
    this.navigation.hidePanel();
    if (this.controlsCollapsed && this.openGroup !== 'search') this.setOpenGroup('search', false);
    this.transitDetails.open(feature, lines, back);
    return true;
  }

  closeInspection(): void { this.transitDetails.close(); }

  handleBack(): boolean {
    if (this.dialog.open) this.dialog.close();
    else if (!this.layerPanel.hidden) this.backLayers();
    else if (this.showingPlace) this.backPlace();
    else if (!this.results.hidden || !this.searchStatus.hidden || this.input === document.activeElement) {
      this.input.blur(); this.closeSearch();
    } else if (!this.transitDetails.panel.hidden) this.transitDetails.back(false);
    else return this.navigation.handleBack();
    return true;
  }

  resetSearch(sceneChanged: boolean): void {
    this.deferredSearch = undefined;
    this.transitDetails.close();
    if (sceneChanged || (this.results.hidden && this.searchStatus.hidden)) {
      this.closeSearch();
      this.input.value = '';
    }
    if (sceneChanged) {
      this.indexedInputs = undefined;
      this.sources = {};
      this.categories.replaceChildren(); this.candidates = [];
      this.navigation.setSearchCandidates([], this.locate);
    }
  }
  setSearchIcons(icons: Map<string, ImageData>): void {
    this.icons = icons; this.searchMap.setIcons(icons); this.renderCurrentPlace();
    if (!this.results.hidden) this.renderResults();
  }

  setImmersive(immersive: boolean): void {
    const visible = this.showLayers || immersive;
    if (this.layers.hidden === !visible) return;
    const active = document.activeElement;
    const restoreFocus = !visible && (this.layers.contains(active) || this.edgeTabs.get('layers') === active);
    if (!visible) {
      this.closeLayers();
      if (this.openGroup === 'layers') this.setOpenGroup(null, false);
    }
    this.layers.hidden = !visible;
    this.placeViewOptions?.();
    this.edgeTabs.get('layers')!.hidden = !visible;
    if (restoreFocus) this.focusMap();
  }

  setLayers(layers: Record<string, boolean>, available: Set<string>, enabled: boolean, pending: Set<string>, locked: string[], preset?: LayerPreset): void {
    for (const [key, {input}] of this.checks) {
      input.parentElement!.hidden = !available.has(key) || !(key in layers);
      input.checked = layers[key] !== false; input.disabled = !enabled || pending.has(key) || locked.includes(key);
    }
    for (const {section} of this.sections) section.hidden = !section.querySelector(':scope > label:not([hidden])');
    const transit = available.has('transit') ? 'transit' : 'metro';
    for (const [key, input] of this.presetButtons) {
      const layer = key === 'transit' ? transit : key;
      input.parentElement!.hidden = key !== 'default' && key !== 'standard' && (!available.has(layer) || !(layer in layers));
      input.disabled = !enabled;
      input.checked = key === preset;
    }
  }

  setGuideAvailable(available: boolean): void { this.actions.help.enable(available); }
  setMapTransitModes(modes: ReadonlySet<string>, excluded: ReadonlySet<string>, visible: boolean): void {
    this.transitModes.hidden = !visible || !modes.size;
    const inputs = this.transitModeList.querySelectorAll('input');
    if (inputs.length === modes.size && [...inputs].every(input => modes.has(input.value))) {
      for (const input of inputs) input.checked = !excluded.has(input.value);
    } else this.transitModeList.replaceChildren(...transitModeOptions(modes, excluded, this.setMapTransitMode));
  }
  setZoomAvailability(zoomIn: boolean, zoomOut: boolean): void {
    this.actions.zoomIn.enable(zoomIn); this.actions.zoomOut.enable(zoomOut);
  }
  setRotationAvailability(available: boolean): void {
    for (const {button} of this.rotationButtons) button.disabled = !available;
  }

  showGuide(automatic: boolean): void {
    if (this.dialog.open || this.root.hidden || this.actions.help.toolbar.disabled) return;
    this.guideOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.closeSearch(); this.guideAutomatic = automatic; this.acknowledged = false;
    this.dialog.showModal(); this.guideEvent('mapInteractionGuideOpened');
  }

  private setOpenGroup(group: EdgeGroup | null, closeNavigation = true): void {
    if (group !== 'search') this.transitDetails.close();
    const active = document.activeElement;
    this.closeSearch(); this.closeLayers();
    if (closeNavigation) this.navigation.hidePanel();
    this.openGroup = group;
    document.documentElement.dataset.previewOpenGroup = group ?? '';
    for (const [key, tab] of this.edgeTabs) tab.setAttribute('aria-expanded', String(group === key));
    if (group === 'layers') this.showLayerPanel();
    // 折叠使用 display:none，旧版 WKWebView 没有 checkVisibility()。
    if (active && !active.getClientRects().length) (group ? this.edgeTabs.get(group)! : this.collapseToggle).focus();
  }

  private translateCollapse(): void {
    setButtonContent(this.collapseToggle, text(this.controlsCollapsed ? 'expand' : 'collapse'), 'arrows-up-down');
    this.collapseToggle.setAttribute('aria-expanded', String(!this.controlsCollapsed));
  }

  private translate(): void {
    this.transitDetails.render(false); this.renderCurrentPlace();
    this.categories.setAttribute('aria-label', text('poi'));
    this.renderCategories();
    this.input.placeholder = text('search'); this.input.setAttribute('aria-label', text('search'));
    this.results.setAttribute('aria-label', text('search'));
    this.root.querySelector('#preview-search-help')!.textContent = text('searchHelp');
    setButtonContent(this.layerToggle, text('layers'), 'stack-2');
    this.layerTitle.textContent = text(this.layerHome.hidden ? 'advancedLayers' : 'layers');
    this.presetTitle.textContent = text('layerPresets');
    this.viewTitle.textContent = i18n.t('simulation_view');
    this.moreButton.textContent = text('advancedLayers');
    setButtonContent(this.layerBack, i18n.t('controls_back'), 'arrow-back-up');
    for (const [key, input] of this.presetButtons) input.nextElementSibling!.textContent = text(layerPresets[key]);
    this.transitModesTitle.textContent = i18n.t('navigation_transitOptions');
    for (const caption of this.transitModeList.querySelectorAll<HTMLElement>('[data-navigation-key]'))
      caption.textContent = i18n.t('navigation_' + caption.dataset.navigationKey);
    setButtonContent(this.layerClose, text('close'), 'x');
    for (const action of [this.actions.zoomIn, this.actions.zoomOut, this.actions.help]) action.translate();
    this.layerToggle.title = text('layers');
    for (const {caption, key} of this.rotationButtons) caption.textContent = text(key);
    this.translateCollapse();
    for (const [group, tab] of this.edgeTabs) setButtonContent(tab,
      text(group === 'search' ? 'searchRoutes' : group === 'layers' ? 'layers' : 'actions'),
      group === 'search' ? 'search' : group === 'layers' ? 'stack-2' : 'adjustments');
    this.title.textContent = text('title'); setButtonContent(this.confirm, text('gotIt'), 'check');
    for (const {heading, key} of this.sections) heading.textContent = text(key);
    for (const row of this.guideRows) { row.title.textContent = text(row.key); row.description.textContent = text(row.help); }
    for (const [key, {label}] of this.checks) label.textContent = text(key === 'transit' ? 'metro' : key as TextKey);
    if (!this.categories.querySelector('[aria-pressed=true]') && (!this.results.hidden || !this.searchStatus.hidden)) this.search();
  }

  private renderCategories(): void {
    const selected = this.categories.querySelector<HTMLElement>('[aria-pressed=true]')?.dataset.category;
    this.categories.replaceChildren();
    for (const {key, icon, items} of placeCategories(this.candidates)) {
      const chip = document.createElement('button');
      chip.type = 'button'; chip.dataset.kind = icon; chip.setAttribute('aria-pressed','false');
      chip.dataset.category = key; chip.append(categoryIcon(key, icon), i18n.t(key));
      const select = () => {
        this.input.value = i18n.t(key);
        this.groups = categoryGroups(items);
        this.collapsed.clear(); this.limits.clear(); this.showResults();
        chip.setAttribute('aria-pressed', 'true');
      };
      chip.onclick = () => {
        openPreviewPanel(this.root, 'search');
        const active = chip.getAttribute('aria-pressed') === 'true';
        this.closeSearch(); this.input.blur();
        if (!active) { this.loadPlaces(); select(); }
      };
      this.categories.append(chip);
      if (selected === key) {
        if (this.previous) chip.setAttribute('aria-pressed', 'true');
        else select();
      }
    }
  }

  private search(): void {
    this.categories.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
    if (this.deferredSearch) {
      this.candidates = searchCandidates(this.deferredSearch());
      this.deferredSearch = undefined;
      this.navigation.setSearchCandidates(this.candidates, this.locate);
    }
    this.groups = searchGroups(this.candidates, this.input.value);
    this.collapsed.clear(); this.limits.clear(); this.showResults(200);
  }

  private showResults(delay = 0): void {
    this.matches = this.groups.flatMap(group => group.items);
    this.renderResults();
    this.results.scrollTop = 0;
    this.searchMap.show(this.matches, this.results, delay);
  }

  private renderResults(focusId?: string): void {
    this.results.replaceChildren(); this.rows = []; this.selected = -1;
    const addRow = (element: HTMLElement, activate: () => void, parent?: HTMLElement) => {
      element.setAttribute('role', 'treeitem'); element.setAttribute('aria-selected', 'false');
      this.rows.push({element, activate, parent});
    };
    let offset = 0;
    this.groups.forEach((group, groupIndex) => {
      const start = offset; offset += group.items.length;
      const section = document.createElement('div'), heading = document.createElement('div');
      section.id = `preview-search-group-${groupIndex}`; section.className = 'preview-search-group';
      const expanded = !this.collapsed.has(group.key);
      section.setAttribute('aria-expanded', String(expanded));
      heading.className = 'preview-search-heading'; heading.id = `${section.id}-label`;
      section.setAttribute('aria-labelledby', heading.id);
      const arrow = document.createElement('span'), label = document.createElement('span'), count = document.createElement('span');
      arrow.textContent = expanded ? '▾' : '▸'; arrow.setAttribute('aria-hidden', 'true');
      label.textContent = group.label; if (group.locale) label.lang = group.locale;
      count.textContent = i18n.t('search_count', {count: group.items.length,
        number: group.items.length.toLocaleString(i18n.language)});
      count.className = 'preview-search-count'; heading.append(arrow, label, count);
      const toggle = () => {
        if (expanded) this.collapsed.add(group.key); else this.collapsed.delete(group.key);
        this.renderResults(section.id);
      };
      heading.onclick = toggle; addRow(section, toggle); section.append(heading); this.results.append(section);
      if (!expanded) return;
      const children = document.createElement('div'); children.setAttribute('role', 'group'); section.append(children);
      const limit = this.limits.get(group.key) ?? 5;
      group.items.slice(0, limit).forEach((item, index) => {
        const option = document.createElement('div'); option.id = `${section.id}-item-${index}`;
        option.className = 'preview-search-option';
        const name = document.createElement('span'); name.textContent = item.name;
        const number = document.createElement('b'); number.className = 'search-number';
        number.textContent = String(start + index + 1);
        option.dataset.index = String(start + index);
        option.append(number, placeIcon(item, this.icons));
        option.onpointerenter = () => this.searchMap.hover(start + index);
        option.onpointerleave = () => this.searchMap.hover(-1);
        option.append(name);
        if (item.context && item.context !== item.name) {
          const context = document.createElement('small');
          context.textContent = item.context; name.append(context);
        }
        const activate = () => this.choose(item);
        option.onclick = activate; addRow(option, activate, section); children.append(option);
      });
      if (limit < group.items.length) {
        const more = document.createElement('div'); more.id = `${section.id}-more`; more.className = 'preview-search-more';
        more.textContent = i18n.t('search_more');
        const activate = () => {
          this.limits.set(group.key, limit + 20); this.renderResults(`${section.id}-item-${limit}`);
        };
        more.onclick = activate; addRow(more, activate, section); children.append(more);
      }
    });
    this.results.hidden = !this.groups.length;
    this.searchStatus.hidden = !this.input.value.trim() || !!this.groups.length;
    this.searchStatus.textContent = text('empty');
    this.input.setAttribute('aria-expanded', String(!this.results.hidden)); this.input.removeAttribute('aria-activedescendant');
    if (focusId) { this.selected = this.rows.findIndex(row => row.element.id === focusId); this.updateSelected(); }
  }

  private updateSelected(): void {
    this.rows.forEach(({element}, index) => element.setAttribute('aria-selected', String(index === this.selected)));
    const selected = this.rows[this.selected]?.element;
    this.searchMap.hover(Number(selected?.dataset.index ?? -1));
    if (selected) {
      this.input.setAttribute('aria-activedescendant', selected.id);
      (selected.querySelector('.preview-search-heading') ?? selected).scrollIntoView({block: 'nearest'});
    }
  }

  private hover(index: number): void {
    this.searchMap.hover(index);
    this.results.querySelector('.pin-hover')?.classList.remove('pin-hover');
    if (index < 0) return;
    const item = this.matches[index];
    const group = this.groups.find(group => group.items.includes(item))!;
    const count = group.items.indexOf(item) + 1;
    const expanded = this.collapsed.delete(group.key);
    if (expanded || count > (this.limits.get(group.key) ?? 5)) {
      this.limits.set(group.key, Math.max(count, this.limits.get(group.key) ?? 5));
      this.renderResults();
    }
    const row = this.results.querySelector<HTMLElement>(`[data-index="${index}"]`)!;
    row.classList.add('pin-hover'); row.scrollIntoView({block: 'nearest'});
  }

  private choose(item: Candidate): void {
    this.previous = {query: this.input.value, scroll: this.results.scrollTop};
    this.input.blur(); this.input.value = item.name;
    this.results.hidden = true; this.input.setAttribute('aria-expanded', 'false');
    this.hover(-1);
    if (this.inspectTransit(item.feature.properties, () => this.backPlace())) {
      this.searchMap.detail(item, this.transitDetails.panel);
      return;
    }
    this.openPlace(item);
  }

  get showingPlace(): boolean { return !this.place.hidden; }

  private openPlace(item: Candidate, edit?: () => void): void {
    this.currentPlace = {item, edit};
    this.renderCurrentPlace();
    this.searchMap.detail(item, this.place);
  }

  private renderCurrentPlace(): void {
    if (!this.currentPlace) return;
    const {item, edit} = this.currentPlace;
    renderPlace(this.place, item, this.icons, this.sources.districts?.features ?? [], this.navigation,
      this.previous ? () => this.backPlace() : undefined, () => this.closeSearch(), edit);
  }

  inspectBuilding(feature: Feature, edit: (() => void) | undefined, release: () => void): boolean {
    const p = feature.properties;
    const id = p.geometryRole === 'building' ? p.placeBuildingId ?? p.buildingId : p.sourceKind === 'building' ? p.sourceId : undefined;
    if (id == null || p.stationId != null) return false;
    const key = 'buildings:' + id;
    const item = this.candidates.find(candidate => candidate.key === key);
    if (item?.feature.properties.stationId != null) return false;
    openPreviewPanel(this.root, 'search'); this.navigation.hidePanel();
    if (this.controlsCollapsed && this.openGroup !== 'search') this.setOpenGroup('search', false);
    this.loadPlaces(); this.releasePlace = release;
    const name = p.placeName || p.name || p.categoryName || text('building');
    this.openPlace(item ?? {key, feature, name, names: [], context: placeContext(p, name),
      kind: 'building', categoryId: p.categoryId, categoryName: p.categoryName,
      categoryLocale: p.categoryLocale, iconKey: p.iconImage ?? p.iconKey}, edit);
    return true;
  }

  pickResult(props?: Feature['properties']): boolean {
    if (this.results.hidden) return false;
    const item = props && this.matches.find(item => item.feature.properties.featureId === props.featureId
      || item.roadParts?.some(part => part.properties.roadId === props.roadId));
    if (item) this.choose(item);
    return true;
  }

  dismissInspectorPlace(): void {
    if (!this.releasePlace) return;
    this.releasePlace = undefined; this.closeSearch();
  }

  closePlace(): void {
    if (this.showingPlace || this.previous) this.closeSearch();
  }

  private backPlace(): void {
    if (!this.previous) { this.closeSearch(); return; }
    this.place.hidden = true; this.place.replaceChildren(); this.currentPlace = undefined;
    this.results.hidden = false; this.results.scrollTop = this.previous.scroll;
    this.input.value = this.previous.query; this.input.setAttribute('aria-expanded', 'true');
    this.previous = undefined; this.searchMap.back();
  }

  private layerOpener?: HTMLButtonElement;
  private closeLayers(focus = false): void {
    const opener = this.layerOpener;
    this.layerOpener = undefined;
    this.layerPanel.hidden = true; this.layerToggle.setAttribute('aria-expanded', 'false');
    if (focus) {
      if (this.controlsCollapsed) this.setOpenGroup(null);
      const fallback = this.controlsCollapsed ? this.edgeTabs.get('layers')! : this.layerToggle;
      (opener?.getClientRects().length ? opener : fallback).focus();
    }
  }
  private closeSearch(): void {
    if (this.previous) this.transitDetails.close();
    this.previous = undefined;
    this.place.hidden = true; this.place.replaceChildren(); this.currentPlace = undefined;
    this.releasePlace?.(); this.releasePlace = undefined;
    this.searchMap.clear(); this.matches = [];
    const selected = this.categories.querySelector('[aria-pressed=true]');
    if (selected) { this.input.value = ''; selected.setAttribute('aria-pressed','false'); }
    this.results.replaceChildren(); this.results.hidden = true; this.searchStatus.hidden = true; this.rows = []; this.groups = []; this.selected = -1;
    this.input.setAttribute('aria-expanded', 'false'); this.input.removeAttribute('aria-activedescendant');
  }

  dispose(): void {
    this.closeSearch(); this.abort.abort();
    document.documentElement.classList.remove('preview-controls-collapsed');
    delete document.documentElement.dataset.previewOpenGroup;
    i18n.off('languageChanged', this.languageChanged); this.root.remove(); this.dialog.remove();
  }
}
