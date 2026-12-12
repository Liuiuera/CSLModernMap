import createGraph from 'ngraph.graph';
import {aStar} from 'ngraph.path';
import Flatbush from 'flatbush';
import {isBoarding, itinerary} from './itinerary';
import {TimePlanner} from './time-planner';
import {JourneyTiming, preferenceSeconds} from './journey-timing';
import {validTimeModel} from './line-timing';
import {itinerarySignature, transitCandidates} from './candidates';
import {cumulative, distance, planarDistance, pointAt, slice} from './geometry';
import {RoutingError} from './types';
import type {DrivingCandidate, DrivingPreferences, DrivingProfile, Edge, Maneuver, NavigationPackage, RouteResult, RoutingProfile, Snap, SnapTarget, TransitCandidate, TransitCost, TransitGenerator, TransitPreference, XYZ} from './types';

type State = {position: XYZ};
type Cost = {cost: number};
type Segment = {ref: string; index: number};
const START = '@origin', GOAL = '@destination';
const DURATION_WAIT_FACTOR = 1.3;
const finitePoint = (p: unknown): p is XYZ => Array.isArray(p) && p.length === 3 && p.every(Number.isFinite);

export class Router {
  readonly graph = createGraph<State, Cost>();
  readonly transitionCount: number;
  private readonly edges = new Map<string, Edge>();
  private readonly byGeometry = new Map<string, Edge[]>();
  private readonly incoming = new Map<string, Edge[]>();
  private readonly outgoing = new Map<string, Edge[]>();
  private readonly junctions = new Set<string>();
  private readonly lengths = new Map<string, number[]>();
  private readonly segments: Segment[] = [];
  private readonly index: Flatbush | null;
  private readonly exactNodeGeometry: boolean;
  private drivingPreferences: DrivingPreferences = {};
  private profile: RoutingProfile = 'car-shortest';
  private minimumCostPerMeter = 1;
  private minimumSecondsPerMeter = Infinity;
  private minimumLengthRatio = 1;
  private readonly durationModel: string | null;
  private transitRouter?: Router;
  private planner?: TimePlanner;
  private timing?: JourneyTiming;
  private transitCost!: TransitCost;
  private excludedModes?: ReadonlySet<string>;
  private costConfigId?: TransitPreference;

  private setTransitCost(config: TransitPreference = 'balanced'): void {
    const model = this.data.costModel!;
    if (model.id === 'transit-roads-v1') {
      if (config !== 'balanced') throw new RoutingError('INVALID_QUERY', 'Unsupported legacy transit preference');
      this.transitCost = {walkFactor: model.walkFactor!, boardingCost: model.boardingCost!};
      this.costConfigId = undefined;
    } else {
      if (!Object.hasOwn(model.preferences!, config)) throw new RoutingError('INVALID_QUERY', 'Unknown transit preference');
      this.transitCost = model.preferences![config]; this.costConfigId = config;
    }
  }

  private boardingCost(from: Edge | undefined, to: Edge): number {
    return this.transitNetwork && isBoarding(from, to) ? this.transitCost.boardingCost : 0;
  }

  private edgeCost(edge: Edge): number {
    if (this.profile === 'car-fastest') return edge.lengthM*this.secondsPerMeter(edge);
    if (this.profile === 'car-balanced') return edge.lengthM*this.recommendedCostPerMeter(edge);
    return edge.lengthM * (this.transitNetwork ? edge.mode === 'RIDE' ? 1 : this.transitCost.walkFactor
      : 1);
  }

  private roadPreferenceFactor(level: string): number {
    if (level === 'HIGHWAY' && this.drivingPreferences.preferHighways) return this.data.costModel!.drivingPreferences!.highwayFactor;
    if (level === 'MAIN' && this.drivingPreferences.preferMainRoads) return this.data.costModel!.drivingPreferences!.mainRoadFactor;
    return 1;
  }

  private recommendedCostPerMeter(edge: Edge): number {
    let factor = edge.recommendedCostPerMeter!*this.roadPreferenceFactor(edge.level);
    if (this.drivingPreferences.avoidCongestion && edge.congestion != null) {
      const model = this.data.costModel!, jamSquared = edge.congestion**2;
      // Replace the traffic factor already included in the exported base cost.
      factor *= (1+model.drivingPreferences!.congestionWeight*jamSquared)/(1+model.congestionWeight!*jamSquared);
    }
    return factor;
  }

  private secondsPerMeter(edge: Edge): number {
    const limit = edge.speedLimitMps ?? 60/3.6;
    if (this.durationModel === 'car-speed-limit-v1') return 1/limit;
    const speed = Math.min(limit, edge.congestion == null ? 60/3.6 : Math.max(5/3.6, limit*(1-edge.congestion)));
    return DURATION_WAIT_FACTOR/speed;
  }

  constructor(readonly data: NavigationPackage, private readonly transitNetwork = false) {
    this.durationModel = transitNetwork ? null : data.durationModel ?? 'car-speed-traffic-v2';
    if (transitNetwork) {
      const model = data.costModel;
      const valid = (cost: TransitCost | undefined, legacy = false) => cost
        && Number.isFinite(cost.walkFactor) && cost.walkFactor >= 1
        && Number.isFinite(cost.boardingCost) && (legacy ? cost.boardingCost >= 0 : cost.boardingCost > 0);
      if (!model || (model.id === 'transit-roads-v1'
        ? !valid(model as TransitCost, true)
        : !['transit-roads-v2', 'transit-roads-v3'].includes(model.id) || !model.preferences
          || model.id === 'transit-roads-v3' && !validTimeModel(model.timeModel)
          || Object.keys(model.preferences).length !== 3
          || !(['balanced', 'less-walking', 'fewer-transfers'] as const).every(key => valid(model.preferences![key]))))
        throw new RoutingError('DATA_INCOMPLETE', 'Invalid transit cost model');
      this.setTransitCost();
    }
    const preferenceModel = data.costModel?.drivingPreferences;
    if (preferenceModel !== undefined) {
      const weight = data.costModel!.congestionWeight;
      if (!preferenceModel || data.costModel!.id !== 'car-balanced-v1'
          || ![preferenceModel.highwayFactor, preferenceModel.mainRoadFactor].every(factor =>
            Number.isFinite(factor) && factor > 0 && factor <= 1)
          || typeof weight !== 'number' || !Number.isFinite(weight) || weight < 0
          || !Number.isFinite(preferenceModel.congestionWeight) || preferenceModel.congestionWeight < weight)
        throw new RoutingError('DATA_INCOMPLETE', 'Invalid driving preference model');
    }
    if (data.routingSchemaVersion !== 1 || !data.snapshotId || !data.graphRevision
        || !data.costRevision || !data.nodes || !data.geometries || !Array.isArray(data.edges)
        || data.durationModel !== undefined && !['car-speed-limit-v1', 'car-speed-traffic-v2'].includes(data.durationModel))
      throw new RoutingError('DATA_INCOMPLETE');
    for (const [ref, points] of Object.entries(data.geometries)) {
      if (!Array.isArray(points) || points.length < 2 || !points.every(finitePoint))
        throw new RoutingError('DATA_INCOMPLETE', `Invalid geometry: ${ref}`);
      const lengths = cumulative(points);
      if (!transitNetwork && lengths.at(-1)! <= 0) throw new RoutingError('DATA_INCOMPLETE', `Zero length: ${ref}`);
      this.lengths.set(ref, lengths);
    }
    this.graph.beginUpdate();
    let exactNodeGeometry = true;
    for (const edge of data.edges) {
      const from = data.nodes[edge.fromNode], to = data.nodes[edge.toNode];
      const points = data.geometries[edge.geometryRef];
      const geometryLength = this.lengths.get(edge.geometryRef)?.at(-1);
      if (typeof edge.id !== 'string' || (!transitNetwork && !edge.id.startsWith('road:')) || this.edges.has(edge.id)
          || typeof edge.sourceSegmentId !== 'string' || typeof edge.reverse !== 'boolean'
          || !finitePoint(from) || !finitePoint(to)
          || !points || edge.modeAccess !== 'allowed' || !edge.directionEvidence
          || (transitNetwork && !['WALK', 'ACCESS', 'RIDE'].includes(edge.mode))
          || (transitNetwork && edge.mode === 'RIDE' && (
            !edge.fromNode.startsWith('stop:') || !edge.toNode.startsWith('stop:')
            || !edge.lineId || !edge.routeId || typeof edge.transitKind !== 'string'
            || !Number.isInteger(edge.fromStopIndex) || edge.fromStopIndex! < 0
            || !Number.isInteger(edge.toStopIndex) || edge.toStopIndex! < 0
            || typeof edge.fromStop !== 'string' || typeof edge.toStop !== 'string'
            || typeof edge.color !== 'string' || typeof edge.schematic !== 'boolean'))
          || !Number.isFinite(edge.lengthM) || edge.lengthM < 0 || (!transitNetwork && edge.lengthM === 0)
          || (edge.widthM !== undefined && (!Number.isFinite(edge.widthM) || edge.widthM < 0))
          || (edge.recommendedCostPerMeter !== undefined && (!Number.isFinite(edge.recommendedCostPerMeter) || edge.recommendedCostPerMeter <= 0))
          || (data.costModel?.id === 'car-balanced-v1' && edge.recommendedCostPerMeter === undefined)
          || (edge.congestion != null && (!Number.isFinite(edge.congestion) || edge.congestion < 0 || edge.congestion > 1))
          || (edge.speedLimitMps != null && (!Number.isFinite(edge.speedLimitMps) || edge.speedLimitMps <= 0))
          || (edge.directionEvidence === 'station-membership' ? !edge.stationObject || edge.mode !== 'ACCESS' || edge.lengthM !== 0
            : Math.abs(edge.lengthM-geometryLength!) > .01)
          || distance(from, points[edge.reverse ? points.length-1 : 0]) > 1
          || distance(to, points[edge.reverse ? 0 : points.length-1]) > 1)
        throw new RoutingError('DATA_INCOMPLETE', `Invalid edge: ${edge.id}`);
      this.edges.set(edge.id, edge);
      this.minimumCostPerMeter = Math.min(this.minimumCostPerMeter, edge.recommendedCostPerMeter ?? 1);
      if (!transitNetwork) {
        this.minimumSecondsPerMeter = Math.min(this.minimumSecondsPerMeter, this.secondsPerMeter(edge));
        this.minimumLengthRatio = Math.min(this.minimumLengthRatio, edge.lengthM/geometryLength!);
      }
      if (exactNodeGeometry) {
        const offset = Math.max(distance(from, points[edge.reverse ? points.length-1 : 0]),
          distance(to, points[edge.reverse ? 0 : points.length-1]));
        exactNodeGeometry = (transitNetwork ? offset < 1e-8 : offset === 0)
          && !(edge.stationObject && distance(from, to) > 0);
      }
      for (const [directory, key] of [[this.incoming, edge.toNode], [this.outgoing, edge.fromNode],
        [this.byGeometry, edge.geometryRef]] as const) {
        const values = directory.get(key) ?? [];
        values.push(edge); directory.set(key, values);
      }
      this.graph.addNode(edge.id, {position: to});
    }
    let transitionCount = 0;
    for (const edge of data.edges) {
      for (const next of this.outgoing.get(edge.toNode) ?? []) {
        if (this.turnAllowed(edge, next)) transitionCount++;
      }
    }
    this.transitionCount = transitionCount;
    const visitVirtualLinks = this.graph.forEachLinkedNode;
    // A* 只枚举当前到达方向的转移，避免常驻每个路口的入度×出度对象。
    this.graph.forEachLinkedNode = (id, visit, oriented) => {
      const edge = this.edges.get(String(id));
      if (edge) for (const next of this.outgoing.get(edge.toNode) ?? []) {
        if (this.turnAllowed(edge, next) && this.permitsEdge(next)) visit(this.graph.getNode(next.id)!, {
          id: `${edge.id}>${next.id}`, fromId: edge.id, toId: next.id, data: {cost: this.edgeCost(next)+this.boardingCost(edge, next)},
        });
      }
      visitVirtualLinks(id, visit, oriented);
    };
    this.graph.endUpdate();
    this.exactNodeGeometry = exactNodeGeometry;
    const arms = new Map<string, number>();
    // 双向边只算一条物理道路；自环在同一节点有两个路口分支。
    for (const [edge] of this.byGeometry.values()) {
      for (const node of [edge.fromNode, edge.toNode]) arms.set(node, (arms.get(node) ?? 0) + 1);
    }
    for (const [node, count] of arms) if (count >= 3) this.junctions.add(node);
    for (const [ref] of this.byGeometry) {
      if (this.lengths.get(ref)!.at(-1) === 0 || transitNetwork && this.byGeometry.get(ref)![0].mode !== 'WALK') continue;
      for (let i = 1; i < data.geometries[ref].length; i++) this.segments.push({ref, index: i});
    }
    this.index = this.segments.length ? new Flatbush(this.segments.length) : null;
    for (const {ref, index} of this.segments) {
      const [a, b] = [data.geometries[ref][index-1], data.geometries[ref][index]];
      this.index!.add(Math.min(a[0], b[0]), Math.min(a[2], b[2]), Math.max(a[0], b[0]), Math.max(a[2], b[2]));
    }
    this.index?.finish();
    if (transitNetwork && data.costModel?.id === 'transit-roads-v3') {
      this.planner = new TimePlanner(data, data.costModel.timeModel!);
      this.timing = new JourneyTiming(data);
    }
  }

  private setDrivingPreferences(options: DrivingPreferences | boolean, profile: RoutingProfile): void {
    const {avoidHighways, preferHighways, preferMainRoads, avoidCongestion} = typeof options === 'boolean'
      ? {avoidHighways: options} : options;
    const values = [avoidHighways, preferHighways, preferMainRoads, avoidCongestion];
    const {capabilities, costModel} = this.data;
    if (values.some(value => value !== undefined && typeof value !== 'boolean')
        || ((profile === 'transit' || this.transitNetwork) && values.some(Boolean))
        || (avoidHighways && (capabilities.avoidHighways !== 'available' || !costModel?.nonHighwayLevels?.length)))
      throw new RoutingError('INVALID_QUERY');
    const roadLevels = costModel?.drivingPreferences && capabilities.roadLevels === 'available';
    const useHighwayPreference = roadLevels && preferHighways && !avoidHighways;
    this.drivingPreferences = {
      ...(avoidHighways ? {avoidHighways: true} : {}),
      ...(useHighwayPreference ? {preferHighways: true} : {}),
      ...(roadLevels && preferMainRoads && !useHighwayPreference ? {preferMainRoads: true} : {}),
      ...(costModel?.drivingPreferences && capabilities.directionalTraffic === 'available' && avoidCongestion
        ? {avoidCongestion: true} : {}),
    };
  }

  private permitsEdge(edge: Edge): boolean {
    if (this.drivingPreferences.avoidHighways) return edge.level !== 'HIGHWAY' && this.data.costModel!.nonHighwayLevels!.includes(edge.level);
    return edge.mode !== 'RIDE' || !this.excludedModes?.has(edge.transitKind!);
  }

  private turnAllowed(from: Edge, to: Edge): boolean {
    return from.toNode === to.fromNode
      && (this.transitNetwork || from.sourceSegmentId !== to.sourceSegmentId || from.reverse === to.reverse);
  }

  private transit(): Router {
    if (!this.data.transit) throw new RoutingError('TRANSIT_UNAVAILABLE');
    return this.transitRouter ??= new Router({...this.data, ...this.data.transit, durationModel: undefined, transit: undefined}, true);
  }

  drivingCandidates(origin: Snap, destination: Snap, preferences: DrivingPreferences | boolean = {}): DrivingCandidate[] {
    const profiles: DrivingProfile[] = this.data.costModel?.id === 'car-balanced-v1'
      ? ['car-balanced', 'car-shortest', 'car-fastest'] : ['car-shortest', 'car-fastest'];
    const routes = new Map<string, DrivingCandidate>();
    for (const profile of profiles) {
      const route = this.route(origin, destination, false, profile, undefined, undefined, undefined, false, preferences);
      // 起终点相同，方向边序列相同时，各段的行驶范围也相同。
      const key = JSON.stringify(route.edgeIds), previous = routes.get(key);
      if (previous) previous.profiles.push(profile);
      else routes.set(key, {route: {...route, costProfile: profile, durationSeconds: route.durationSeconds!}, profiles: [profile]});
    }
    return [...routes.values()];
  }

  async candidates(origin: Snap, destination: Snap, excludedModes?: ReadonlySet<string>): Promise<TransitCandidate[]> {
    if (!this.transitNetwork) return this.transit().candidates(origin, destination, excludedModes);
    const preferences: TransitPreference[] = this.data.costModel!.id !== 'transit-roads-v1'
      ? ['balanced', 'less-walking', 'fewer-transfers'] : ['balanced'];
    const results: {preference: TransitGenerator; route: RouteResult}[] = preferences.map(preference => ({
      preference, route: this.route(origin, destination, false, 'transit', preference, excludedModes),
    }));
    if (this.planner && [...this.planner.unknownModes].some(mode => !excludedModes?.has(mode))) {
      // Use distance preferences for services without timing data.
      for (const [index, preference] of preferences.entries()) {
        // A route without a time already used the distance fallback in route().
        if (results[index].route.durationSeconds === null) continue;
        const route = this.route(origin, destination, false, 'transit', preference, excludedModes, undefined, true);
        if (route.durationSeconds === null) results.push({preference, route});
      }
    }
    if (this.planner && results[0].route.durationSeconds !== null) {
      const latest = results[0].route.durationSeconds + 300;
      const queue = results.filter(({route}) => route.durationSeconds !== null)
        .map(({route}) => ({route, avoided: new Set<string>()}));
      const tried = new Set<string>();
      const seen = new Set(results.map(({route}) => itinerarySignature(route)));
      // Adapted from AFObject/CSLModernMap d81a4eade3.
      for (const {route, avoided} of queue) {
        for (const leg of route.legs!) {
          if (!leg.lineId || tried.size >= 8) continue;
          const lines = new Set(avoided).add(leg.lineId);
          const key = JSON.stringify([...lines].sort());
          if (tried.has(key)) continue;
          tried.add(key);
          let alternative: RouteResult;
          try {
            alternative = this.route(origin, destination, false, 'transit', 'balanced', excludedModes, lines);
          } catch (error) {
            if (error instanceof RoutingError && error.code === 'NO_PATH') continue;
            throw error;
          }
          if (!alternative.boardings || alternative.durationSeconds! > latest) continue;
          const signature = itinerarySignature(alternative);
          if (!seen.has(signature)) {
            seen.add(signature); results.push({preference: 'avoid-line', route: alternative});
          }
          // The same ride under a different exclusion can lead to a new combination.
          queue.push({route: alternative, avoided: lines});
        }
      }
    }
    this.setTransitCost('balanced');
    const ranked = await transitCandidates(results, this.data.graphRevision, this.edges, this.transitCost);
    if (ranked.length <= 5) return ranked;
    const chosen = new Set(ranked.filter(route => !route.generatedBy.includes('avoid-line')).slice(0, 5));
    for (const route of ranked) if (chosen.size < 5) chosen.add(route);
    return ranked.filter(route => chosen.has(route));
  }

  snap(position: XYZ, profile: RoutingProfile = 'car-shortest', target?: SnapTarget, preferences: DrivingPreferences | boolean = {}): Snap[] {
    this.setDrivingPreferences(preferences, profile);
    if (profile === 'transit' && !this.transitNetwork) return this.transit().snap(position, profile, target);
    if (!finitePoint(position)) throw new RoutingError('INVALID_ENDPOINT');
    const {avoidHighways} = this.drivingPreferences;
    const roadIds = target?.roadIds ?? (target?.roadId ? [target.roadId] : undefined);
    const selectedRoads = avoidHighways && roadIds ? new Set(roadIds) : undefined;
    if (selectedRoads && !this.data.edges.some(edge =>
      selectedRoads.has(edge.sourceSegmentId) && this.permitsEdge(edge))) throw new RoutingError('EXCLUDED_ROAD_ENDPOINT');
    if (this.transitNetwork && target && this.data.stationObjects) {
      const ids = new Set(target.stopIds);
      const fraction = ids.size === 1 ? 1 : 0;
      let nearest: Snap | undefined, nearestDistance = Infinity;
      for (const [owner, object] of Object.entries(this.data.stationObjects)) {
        const building = !ids.size && target.buildingId && object.buildingIds?.includes(target.buildingId);
        for (const platform of object.platforms) {
          if (!building && !ids.has(platform)) continue;
          const ref = `inside:${owner}:${platform}`;
          if (this.byGeometry.get(ref)?.[0].stationObject !== owner) continue;
          const points = this.data.geometries[ref];
          const distanceM = planarDistance(position, points[1]);
          if (distanceM >= nearestDistance) continue;
          nearestDistance = distanceM;
          nearest = {geometryRef: ref, fraction, stationObject: owner, platformId: platform,
            position: points[fraction], distanceM: 0, mode: 'ACCESS', name: '', direction: 'both'};
        }
      }
      if (nearest) return [nearest];
    }
    if (!this.index) throw new RoutingError('DATA_INCOMPLETE');
    const candidates = new Map<string, Snap>();
    for (const radius of [30, 100, 300]) {
      for (const id of this.index.search(position[0]-radius, position[2]-radius, position[0]+radius, position[2]+radius)) {
        const {ref, index} = this.segments[id];
        const edge = this.byGeometry.get(ref)![0];
        if (avoidHighways && (!this.permitsEdge(edge) || selectedRoads && !selectedRoads.has(edge.sourceSegmentId))) continue;
        const points = this.data.geometries[ref], a = points[index-1], b = points[index];
        const dx = b[0]-a[0], dz = b[2]-a[2], squared = dx*dx+dz*dz;
        const t = squared > 0 ? Math.max(0, Math.min(1, ((position[0]-a[0])*dx+(position[2]-a[2])*dz)/squared)) : 0;
        const projected = a.map((v, k) => v + t*(b[k]-v)) as XYZ;
        const distanceM = planarDistance(position, projected);
        if (distanceM > radius || (candidates.get(ref)?.distanceM ?? Infinity) <= distanceM) continue;
        const edges = this.byGeometry.get(ref)!;
        const lengths = this.lengths.get(ref)!;
        candidates.set(ref, {geometryRef: ref,
          fraction: (lengths[index-1]+t*(lengths[index]-lengths[index-1]))/lengths.at(-1)!,
          position: projected, distanceM, name: edges[0].name, mode: edges[0].roadMode ?? edges[0].mode,
          direction: edges.length > 1 ? 'both' : edges[0].reverse ? 'backward' : 'forward'});
      }
      if (candidates.size) break;
    }
    if (!candidates.size) throw new RoutingError('SNAP_NOT_FOUND');
    return [...candidates.values()].sort((a, b) => a.distanceM-b.distanceM || a.geometryRef.localeCompare(b.geometryRef)).slice(0, 8);
  }

  route(origin: Snap, destination: Snap, knownRulesOnly = false, profile: RoutingProfile = 'car-shortest',
    costConfigId?: TransitPreference, excludedModes?: ReadonlySet<string>,
    avoidedLines?: ReadonlySet<string>, distanceSearch = false, preferences: DrivingPreferences | boolean = {}): RouteResult {
    this.setDrivingPreferences(preferences, profile);
    if (profile === 'transit' && !this.transitNetwork)
      return this.transit().route(origin, destination, knownRulesOnly, profile, costConfigId, excludedModes);
    if (this.transitNetwork) {
      this.setTransitCost(costConfigId);
      this.excludedModes = excludedModes;
    }
    else if (costConfigId !== undefined) throw new RoutingError('INVALID_QUERY');
    if (knownRulesOnly) throw new RoutingError('RULE_COVERAGE_INCOMPLETE');
    if (profile !== 'car-shortest' && !(profile === 'transit' && this.transitNetwork)
        && !(profile === 'car-fastest' && !this.transitNetwork)
        && (profile !== 'car-balanced' || this.data.costModel?.id !== 'car-balanced-v1'))
      throw new RoutingError('INVALID_QUERY');
    this.profile = profile;
    const {avoidHighways} = this.drivingPreferences;
    for (const snap of [origin, destination]) {
      if (!this.byGeometry.has(snap.geometryRef) || !Number.isFinite(snap.fraction) || snap.fraction < 0 || snap.fraction > 1)
        throw new RoutingError('INVALID_ENDPOINT');
      if (avoidHighways && !this.permitsEdge(this.byGeometry.get(snap.geometryRef)![0])) throw new RoutingError('EXCLUDED_ROAD_ENDPOINT');
      if (this.timing && (!Number.isFinite(snap.distanceM) || snap.distanceM < 0 || snap.stationObject && snap.distanceM !== 0))
        throw new RoutingError('INVALID_ENDPOINT');
      if (this.transitNetwork && (this.byGeometry.get(snap.geometryRef)![0].mode !== 'WALK'
          || snap.stationObject !== undefined || snap.platformId !== undefined)) {
        const owner = snap.stationObject, id = snap.platformId;
        if (!owner || !id || !this.data.stationObjects?.[owner]?.platforms.includes(id)
            || snap.geometryRef !== `inside:${owner}:${id}` || ![0, 1].includes(snap.fraction))
          throw new RoutingError('INVALID_ENDPOINT');
      }
    }
    const startEdges = this.byGeometry.get(origin.geometryRef)!;
    const endEdges = this.byGeometry.get(destination.geometryRef)!;
    const startPosition = pointAt(this.data.geometries[origin.geometryRef], this.lengths.get(origin.geometryRef)!, origin.fraction);
    const endPosition = pointAt(this.data.geometries[destination.geometryRef], this.lengths.get(destination.geometryRef)!, destination.fraction);
    const finish = (parts: RouteResult['traversals']) => {
      const result = this.result(parts, [startPosition, endPosition]);
      if (!this.timing) return result;
      const route = this.timing.estimate(result, origin, destination);
      if (route.durationSeconds !== null) {
        route.cost = preferenceSeconds(route, this.costConfigId!, this.timing.model);
        route.costUnit = this.costConfigId === 'balanced' ? 'seconds' : 'preference-seconds';
      }
      return route;
    };
    const endpointNode = (snap: Snap, edge: Edge): string | undefined => snap.fraction === 0
      ? edge.reverse ? edge.toNode : edge.fromNode : snap.fraction === 1
      ? edge.reverse ? edge.fromNode : edge.toNode : undefined;
    const startNode = endpointNode(origin, startEdges[0]), endNode = endpointNode(destination, endEdges[0]);
    if (origin.geometryRef === destination.geometryRef && Math.abs(origin.fraction-destination.fraction) < 1e-10
        || startNode !== undefined && startNode === endNode)
      return finish([]);
    if (this.planner && !distanceSearch) {
      const parts = this.planner.solve(origin, destination, this.costConfigId!, excludedModes, avoidedLines);
      if (parts) return finish(parts);
      if (avoidedLines || ![...this.planner.unknownModes].some(mode => !excludedModes?.has(mode)))
        throw new RoutingError('NO_PATH');
    }
    this.graph.addNode(START, {position: startPosition});
    this.graph.addNode(GOAL, {position: endPosition});
    const initial = new Map<string, number>();
    const final = new Map<string, number>();
    try {
      for (const edge of startEdges) {
        const fraction = edge.reverse ? 1-origin.fraction : origin.fraction;
        this.graph.addLink(START, edge.id, {cost: (1-fraction)*this.edgeCost(edge)});
        initial.set(edge.id, fraction);
      }
      for (const edge of endEdges) {
        const fraction = edge.reverse ? 1-destination.fraction : destination.fraction;
        const terminal = `@terminal:${edge.id}`;
        this.graph.addNode(terminal, {position: endPosition});
        this.graph.addLink(terminal, GOAL, {cost: 0});
        final.set(terminal, fraction);
        for (const incoming of this.incoming.get(edge.fromNode) ?? []) {
          if (this.turnAllowed(incoming, edge)) this.graph.addLink(incoming.id, terminal, {cost: fraction*this.edgeCost(edge)});
        }
        if (fraction === 0) {
          for (const incoming of this.incoming.get(edge.fromNode) ?? [])
            this.graph.addLink(incoming.id, terminal, {cost: 0});
        }
        if (origin.geometryRef === destination.geometryRef) {
          const from = edge.reverse ? 1-origin.fraction : origin.fraction;
          if (fraction >= from) this.graph.addLink(START, terminal, {cost: (fraction-from)*this.edgeCost(edge)});
        }
        for (const startEdge of startEdges) {
          const from = initial.get(startEdge.id)!;
          if (from === 0 && startEdge.fromNode === edge.fromNode)
            this.graph.addLink(START, terminal, {cost: fraction*this.edgeCost(edge)});
        }
      }
      // 恰在路口的起点不携带虚构的入路方向。
      for (const edge of startEdges) {
        if (initial.get(edge.id) !== 0) continue;
        for (const outgoing of this.outgoing.get(edge.fromNode) ?? []) {
          if (!this.permitsEdge(outgoing)) continue;
          this.graph.addLink(START, outgoing.id, {cost: this.edgeCost(outgoing)+this.boardingCost(undefined, outgoing)});
          initial.set(outgoing.id, 0);
        }
      }
      // The congestion replacement only raises costs. Scale the base bound by any road discount.
      const lowerBound = this.profile === 'car-balanced' ? this.minimumCostPerMeter*
        Math.min(this.roadPreferenceFactor('HIGHWAY'), this.roadPreferenceFactor('MAIN'))
        : this.profile === 'car-fastest' ? this.minimumSecondsPerMeter : 1;
      const finder = aStar(this.graph, {oriented: true, distance: (_a, _b, link) => link.data.cost,
        heuristic: (a, b) => this.exactNodeGeometry
          ? planarDistance(a.data.position, b.data.position)*lowerBound*this.minimumLengthRatio : 0});
      const path = finder.find(START, GOAL).reverse();
      if (!path.length) throw new RoutingError('NO_PATH');
      const traversals: RouteResult['traversals'] = [];
      for (let index = 1; index < path.length-1; index++) {
        const id = String(path[index].id), terminal = id.startsWith('@terminal:');
        const edgeId = terminal ? id.slice('@terminal:'.length) : id;
        const from = index === 1 ? initial.get(edgeId) ?? 0 : 0;
        const to = terminal ? final.get(id)! : 1;
        if (to-from > 1e-10) traversals.push({edgeId, fromFraction: from, toFraction: to});
      }
      return finish(traversals);
    } finally {
      this.graph.removeNode(START); this.graph.removeNode(GOAL);
      for (const id of final.keys()) this.graph.removeNode(id);
    }
  }

  private result(traversals: RouteResult['traversals'], emptyGeometry: XYZ[] = []): RouteResult {
    const geometry: XYZ[] = [], maneuvers: Maneuver[] = [];
    const roadNames = new Set<string>();
    let previousPoints: XYZ[] = [];
    let previousEdge: Edge | undefined;
    const durationModel = this.durationModel;
    const trafficDuration = durationModel === 'car-speed-traffic-v2';
    let durationSeconds: number | null = durationModel ? 0 : null;
    let distanceM = 0, cost = 0, missingTraffic = 0, missingSpeed = 0, legacySpeed = 0;
    const trip = this.transitNetwork ? itinerary(this.data, traversals, this.edges) : undefined;
    for (const traversal of traversals) {
      const edge = this.edges.get(traversal.edgeId)!;
      if (edge.name) roadNames.add(edge.name);
      const from = edge.reverse ? 1-traversal.fromFraction : traversal.fromFraction;
      const to = edge.reverse ? 1-traversal.toFraction : traversal.toFraction;
      const points = slice(this.data.geometries[edge.geometryRef], this.lengths.get(edge.geometryRef)!, from, to);
      const length = (traversal.toFraction-traversal.fromFraction)*edge.lengthM;
      const junction = previousEdge !== undefined && this.junctions.has(edge.fromNode);
      const reversesEdge = previousEdge?.geometryRef === edge.geometryRef && previousEdge.reverse !== edge.reverse;
      let kind: Maneuver['kind'] = maneuvers.length ? 'continue' : 'depart';
      if (reversesEdge) kind = 'uTurn';
      else if (junction && previousPoints.length > 1) {
        const previousLengths = cumulative(previousPoints), previousLength = previousLengths.at(-1)!;
        const a = pointAt(previousPoints, previousLengths, Math.max(0, 1-15/Math.max(previousLength, 15)));
        const b = previousPoints.at(-1)!, c = pointAt(points, cumulative(points), Math.min(1, 15/Math.max(length, 15)));
        const cross = (b[0]-a[0])*(c[2]-b[2])-(b[2]-a[2])*(c[0]-b[0]);
        const dot = (b[0]-a[0])*(c[0]-b[0])+(b[2]-a[2])*(c[2]-b[2]);
        const angle = Math.atan2(cross, dot)*180/Math.PI;
        if (Math.abs(angle) >= 150) kind = 'uTurn';
        else if (Math.abs(angle) >= 30) kind = angle > 0 ? 'left' : 'right';
      }
      const last = maneuvers.at(-1);
      if (last && !junction && !reversesEdge) last.distanceM += length;
      else maneuvers.push({kind, roadName: edge.name, distanceM: length});
      for (const point of points) if (!geometry.length || distance(geometry.at(-1)!, point) > 1e-8) geometry.push(point);
      distanceM += length;
      if (this.profile !== 'car-fastest')
        cost += (traversal.toFraction-traversal.fromFraction)*this.edgeCost(edge) + this.boardingCost(previousEdge, edge);
      if (durationSeconds !== null) durationSeconds += length*this.secondsPerMeter(edge);
      if (edge.congestion == null) missingTraffic++;
      if (edge.speedLimitMps == null) missingSpeed++;
      if (edge.speedSource === 'cs1-prefab-legacy') legacySpeed++;
      previousPoints = points;
      previousEdge = edge;
    }
    if (this.profile === 'car-fastest') cost = durationSeconds!;
    maneuvers.push({kind: 'arrive', roadName: '', distanceM: 0});
    if (geometry.length === 1) geometry.push(geometry[0]);
    return {status: 'ok', costProfile: this.profile, cost, durationSeconds, durationModel, roadNames: [...roadNames],
      ...trip, ...this.drivingPreferences,
      ...(this.costConfigId ? {costConfigId: this.costConfigId} : {}),
      costUnit: this.profile === 'car-shortest' ? 'meter' : this.profile === 'car-fastest' ? 'seconds' : 'preference-meter',
      edgeIds: traversals.map(t => t.edgeId), traversals, geometry: geometry.length ? geometry : emptyGeometry,
      distanceM, quality: this.transitNetwork ? {topology: 'native-road-nodes-and-exported-stops', direction: 'exported-stop-order',
        access: 'bidirectional-road-walking', endpointAccess: 'nearest-road', duration: 'unavailable'}
        : {topology: 'native-node-id', direction: 'exported', access: 'native-car-lanes',
        turns: 'unverified', speed: missingSpeed ? 'partial-or-missing' : legacySpeed ? 'prefab-limit' : 'effective-limit',
        traffic: missingTraffic ? 'partial-or-missing' : 'snapshot', endpointAccess: 'nearest-road',
        duration: trafficDuration ? 'speed-and-traffic-with-wait-factor' : 'speed-limit-without-delays'},
      warningCodes: this.transitNetwork ? ['WALK_ALONG_ROADS', 'TIMETABLE_UNAVAILABLE',
        ...(trip!.legs.some(leg => leg.schematic) ? ['TRANSIT_SCHEMATIC'] : []), ...(this.data.rangeLimited ? ['RANGE_LIMITED'] : [])]
        : ['TURN_RULES_UNVERIFIED', 'THIRD_PARTY_RULES_UNVERIFIED',
        ...(missingTraffic ? ['TRAFFIC_MISSING'] : []), ...(missingSpeed ? ['SPEED_LIMIT_MISSING'] : []),
        ...(legacySpeed ? ['PREFAB_SPEED_LIMIT'] : []), ...(this.data.rangeLimited ? ['RANGE_LIMITED'] : [])], maneuvers};
  }
}
