// Adapted from AFObject/CSLModernMap d81a4eade3, time-planner.ts.
import FlatQueue from 'flatqueue';
import {isBoarding} from './itinerary';
import {runningSeconds} from './line-timing';
import {RoutingError} from './types';
import type {Edge, NavigationPackage, RouteResult, Snap, TransitPreference, TransitTimeModel} from './types';

type Step = RouteResult['traversals'][number];
type Tree = {dist: Float64Array; prev: Int32Array; seeds: Map<number, Step>};
type Connections = {stops: Int32Array; meters: Float64Array};
const full = (edge: Edge): Step => ({edgeId: edge.id, fromFraction: 0, toFraction: 1});

export class TimePlanner {
  private readonly nodes = new Map<string, number>();
  private readonly feet: Edge[] = [];
  private readonly to: number[] = [];
  private readonly adjacent: number[][];
  private readonly refs = new Map<string, number[]>();
  private readonly reverse = new Map<string, Edge>();
  private readonly rides: Edge[] = [];
  private readonly running: number[] = [];
  private readonly departures = new Map<number, number[]>();
  private readonly connections = new Map<number, Connections>();
  private readonly connectionLimit: number;
  private endpoints?: {a: Snap; b: Snap; start: Tree; end: Tree};
  readonly unknownModes = new Set<string>();

  constructor(data: NavigationPackage, private readonly model: TransitTimeModel,
              private readonly owners: ReadonlyMap<string, string>) {
    for (const node of Object.keys(data.nodes)) this.nodes.set(node, this.nodes.size);
    this.adjacent = Array.from(this.nodes, () => []);
    for (const edge of data.edges) {
      const from = this.nodes.get(edge.fromNode)!;
      if (edge.mode === 'RIDE') {
        const kind = edge.transitKind!;
        if (!Object.hasOwn(model.vehicles, kind)) { this.unknownModes.add(kind); continue; }
        const index = this.rides.push(edge) - 1;
        this.running.push(runningSeconds(edge, model.vehicles[kind]));
        const list = this.departures.get(from) ?? [];
        list.push(index); this.departures.set(from, list);
      } else {
        const index = this.feet.push(edge) - 1;
        this.to.push(this.nodes.get(edge.toNode)!);
        this.adjacent[from].push(index);
        const list = this.refs.get(edge.geometryRef) ?? [];
        list.push(index); this.refs.set(edge.geometryRef, list);
      }
    }
    for (const pair of this.refs.values()) {
      if (pair.length !== 2 || this.feet[pair[0]].reverse === this.feet[pair[1]].reverse)
        throw new RoutingError('DATA_INCOMPLETE', 'Transit walking edges must be bidirectional');
      const [a, b] = pair.map(i => this.feet[i]);
      this.reverse.set(a.id, b); this.reverse.set(b.id, a);
    }
    // Cache only platform distances. Street predecessors are rebuilt for the winning transfers.
    this.connectionLimit = Math.max(1, Math.floor(16 * 1024 * 1024 / Math.max(1, 12 * this.departures.size)));
  }

  private tree(start: number | Snap): Tree {
    const prev = new Int32Array(this.nodes.size).fill(-1), seeds = new Map<number, Step>();
    return {dist: this.walkingDistances(start, prev, seeds), prev, seeds};
  }

  private walkingDistances(start: number | Snap, prev?: Int32Array, seeds?: Map<number, Step>): Float64Array {
    const dist = new Float64Array(this.nodes.size).fill(Infinity);
    const queue = new FlatQueue();
    if (typeof start === 'number') { dist[start] = 0; queue.push(start, 0); }
    else {
      for (const i of this.refs.get(start.geometryRef)!) {
        const edge = this.feet[i], node = this.to[i];
        const fraction = edge.reverse ? 1-start.fraction : start.fraction;
        const meters = (1-fraction)*edge.lengthM;
        if (meters < dist[node]) {
          dist[node] = meters; queue.push(node, meters);
          if (fraction < 1) seeds!.set(node, {...full(edge), fromFraction: fraction});
        }
      }
    }
    while (queue.length) {
      const meters = queue.peekValue()!, node = queue.pop()!;
      if (meters !== dist[node]) continue;
      for (const i of this.adjacent[node]) {
        const next = this.to[i], total = meters + this.feet[i].lengthM;
        if (total < dist[next]) {
          dist[next] = total;
          if (prev) prev[next] = i;
          queue.push(next, total);
        }
      }
    }
    return dist;
  }

  private fromStop(node: number): Connections {
    let entry = this.connections.get(node);
    if (entry) this.connections.delete(node);
    else {
      const dist = this.walkingDistances(node);
      const stops = [...this.departures.keys()].filter(stop => Number.isFinite(dist[stop]))
        .sort((a, b) => dist[a] - dist[b]);
      entry = {stops: Int32Array.from(stops), meters: Float64Array.from(stops, stop => dist[stop])};
      if (this.connections.size >= this.connectionLimit) this.connections.delete(this.connections.keys().next().value!);
    }
    this.connections.set(node, entry);
    return entry;
  }

  private path(tree: Tree, node: number): Step[] {
    const steps: Step[] = [];
    while (tree.prev[node] >= 0) {
      const edge = this.feet[tree.prev[node]];
      steps.push(full(edge)); node = this.nodes.get(edge.fromNode)!;
    }
    const seed = tree.seeds.get(node);
    if (seed) steps.push(seed);
    return steps.reverse();
  }

  private exitPath(end: Tree, node: number): Step[] {
    return this.path(end, node).reverse().map(step => ({
      edgeId: this.reverse.get(step.edgeId)!.id, fromFraction: 1-step.toFraction, toFraction: 1-step.fromFraction,
    }));
  }

  solve(a: Snap, b: Snap, preference: TransitPreference, excludedModes?: ReadonlySet<string>,
    avoidedLines?: ReadonlySet<string>): Step[] | undefined {
    if (this.endpoints?.a !== a || this.endpoints.b !== b)
      this.endpoints = {a, b, start: this.tree(a), end: this.tree(b)};
    const {start, end} = this.endpoints;
    const walking = this.model.walkSecondsPerMeter * (preference === 'less-walking' ? this.model.lessWalkingFactor : 1);
    const transferPenalty = preference === 'fewer-transfers' ? this.model.extraTransferSeconds : 0;
    const allowed = this.rides.map(edge => !excludedModes?.has(edge.transitKind!) && !avoidedLines?.has(edge.lineId!));
    const cost = new Float64Array(this.rides.length).fill(Infinity);
    const parent = new Int32Array(this.rides.length).fill(-1), queue = new FlatQueue();
    let best = Infinity, winner = -1, join = -1, direct: Step[] = [];
    for (const i of this.refs.get(b.geometryRef)!) {
      const edge = this.feet[i], node = this.to[i];
      if (a.geometryRef === b.geometryRef) {
        const from = edge.reverse ? 1-a.fraction : a.fraction, to = edge.reverse ? 1-b.fraction : b.fraction;
        const score = (to-from)*edge.lengthM*walking;
        if (to >= from && score < best) {
          best = score; join = -1; direct = to > from ? [{edgeId: edge.id, fromFraction: from, toFraction: to}] : [];
        }
      }
      const score = (start.dist[node]+end.dist[node])*walking;
      if (score < best) { best = score; join = node; }
    }
    if (!Number.isFinite(best) && !this.rides.some((edge, i) =>
      allowed[i] && Number.isFinite(end.dist[this.nodes.get(edge.toNode)!]))) return undefined;
    for (const [node, departures] of this.departures) {
      const access = start.dist[node] * walking;
      if (access >= best) continue;
      for (const i of departures) {
        const score = access + this.model.vehicles[this.rides[i].transitKind!][4] + this.running[i];
        if (allowed[i] && score < best) { cost[i] = score; queue.push(i, score); }
      }
    }
    while (queue.length && queue.peekValue()! < best) {
      const score = queue.peekValue()!, i = queue.pop()!;
      if (score !== cost[i]) continue;
      const edge = this.rides[i], node = this.nodes.get(edge.toNode)!;
      const exit = score + end.dist[node]*walking;
      if (exit < best) { best = exit; winner = i; }
      if (score >= best) continue;
      const connections = this.fromStop(node);
      for (let k = 0; k < connections.stops.length; k++) {
        const stop = connections.stops[k], meters = connections.meters[k];
        // Members of one facility have a zero-length walking path in the snapshot.
        if (score + meters*walking >= best) break;
        for (const j of this.departures.get(stop)!) {
          if (!allowed[j]) continue;
          const next = this.rides[j];
          const stay = node === stop && !isBoarding(edge, next);
          const sameStation = node === stop || (this.owners.has(edge.toNode)
            && this.owners.get(edge.toNode) === this.owners.get(next.fromNode));
          const connection = sameStation ? this.model.stationTransferSeconds : Math.max(this.model.minimumTransferMeters, meters)*walking;
          const overhead = stay ? this.model.vehicles[edge.transitKind!][3]
            : connection + this.model.vehicles[next.transitKind!][4] + transferPenalty;
          const total = score + overhead + this.running[j];
          if (total < cost[j] && total < best) { cost[j] = total; parent[j] = i; queue.push(j, total); }
        }
      }
    }
    if (!Number.isFinite(best)) return undefined;
    if (winner < 0) return join < 0 ? direct : [...this.path(start, join), ...this.exitPath(end, join)];
    const sequence: Edge[] = [];
    for (let i = winner; i >= 0; i = parent[i]) sequence.push(this.rides[i]);
    sequence.reverse();
    const steps = this.path(start, this.nodes.get(sequence[0].fromNode)!);
    for (const [i, edge] of sequence.entries()) {
      if (i && sequence[i-1].toNode !== edge.fromNode) {
        const tree = this.tree(this.nodes.get(sequence[i-1].toNode)!);
        steps.push(...this.path(tree, this.nodes.get(edge.fromNode)!));
      }
      steps.push(full(edge));
    }
    return [...steps, ...this.exitPath(end, this.nodes.get(sequence.at(-1)!.toNode)!)];
  }
}
