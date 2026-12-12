// Adapted from AFObject/CSLModernMap d81a4eade3, time-planner.ts.
import FlatQueue from 'flatqueue';
import {isBoarding} from './itinerary';
import {runningSeconds} from './line-timing';
import {RoutingError} from './types';
import type {Edge, NavigationPackage, RouteResult, Snap, TransitPreference, TransitTimeModel} from './types';

type Step = RouteResult['traversals'][number];
type Tree = {dist: Float64Array; prev: Int32Array; seeds: Map<number, Step>};
const EPSILON_SECONDS = 1e-7;
const full = (edge: Edge): Step => ({edgeId: edge.id, fromFraction: 0, toFraction: 1});

export class TimePlanner {
  private readonly nodes = new Map<string, number>();
  private readonly feet: Edge[] = [];
  private readonly to: number[] = [];
  private readonly lengths: number[] = [];
  private readonly adjacent: number[][];
  private readonly refs = new Map<string, number[]>();
  private readonly reverse = new Map<string, Edge>();
  private readonly rides: Edge[] = [];
  private readonly running: number[] = [];
  private readonly scanOrder: number[];
  private readonly arrivals = new Map<number, number[]>();
  private readonly rideFrom: number[] = [];
  private readonly rideTo: number[] = [];
  private readonly departures = new Map<number, number[]>();
  private readonly owners = new Map<string, string>();
  private endpoints?: {a: Snap; b: Snap; start: Tree; end: Tree; lower?: Float64Array};
  readonly unknownModes = new Set<string>();

  constructor(data: NavigationPackage, private readonly model: TransitTimeModel) {
    for (const node of Object.keys(data.nodes)) this.nodes.set(node, this.nodes.size);
    this.adjacent = Array.from(this.nodes, () => []);
    for (const [owner, station] of Object.entries(data.stationObjects ?? {}))
      for (const id of station.platforms) this.owners.set('stop:' + id, owner);
    for (const edge of data.edges) {
      const from = this.nodes.get(edge.fromNode)!;
      if (edge.mode === 'RIDE') {
        const kind = edge.transitKind!;
        if (!Object.hasOwn(model.vehicles, kind)) { this.unknownModes.add(kind); continue; }
        const index = this.rides.push(edge) - 1;
        const to = this.nodes.get(edge.toNode)!;
        this.rideFrom.push(from);
        this.rideTo.push(to);
        const arrivals = this.arrivals.get(to) ?? [];
        arrivals.push(index);
        this.arrivals.set(to, arrivals);
        this.running.push(runningSeconds(edge, model.vehicles[kind]));
        const list = this.departures.get(from) ?? [];
        list.push(index); this.departures.set(from, list);
      } else {
        const index = this.feet.push(edge) - 1;
        this.lengths.push(edge.lengthM);
        this.to.push(this.nodes.get(edge.toNode)!);
        this.adjacent[from].push(index);
        const list = this.refs.get(edge.geometryRef) ?? [];
        list.push(index); this.refs.set(edge.geometryRef, list);
      }
    }
    this.scanOrder = this.rides.map((_, i) => i).sort((a, b) => {
      const x = this.rides[a], y = this.rides[b];
      return x.lineId!.localeCompare(y.lineId!) || x.routeId!.localeCompare(y.routeId!)
        || x.fromStopIndex! - y.fromStopIndex!;
    });
    for (const pair of this.refs.values()) {
      if (pair.length !== 2 || this.feet[pair[0]].reverse === this.feet[pair[1]].reverse)
        throw new RoutingError('DATA_INCOMPLETE', 'Transit walking edges must be bidirectional');
      const [a, b] = pair.map(i => this.feet[i]);
      this.reverse.set(a.id, b); this.reverse.set(b.id, a);
    }
  }

  private tree(start: number | Snap, target?: number): Tree {
    const dist = new Float64Array(this.nodes.size).fill(Infinity);
    const prev = new Int32Array(this.nodes.size).fill(-1);
    const seeds = new Map<number, Step>(), queue = new FlatQueue();
    if (typeof start === 'number') { dist[start] = 0; queue.push(start, 0); }
    else {
      for (const i of this.refs.get(start.geometryRef)!) {
        const edge = this.feet[i], node = this.to[i];
        const fraction = edge.reverse ? 1-start.fraction : start.fraction;
        const meters = (1-fraction)*edge.lengthM;
        if (meters < dist[node]) {
          dist[node] = meters; queue.push(node, meters);
          if (fraction < 1) seeds.set(node, {...full(edge), fromFraction: fraction});
        }
      }
    }
    this.walk(queue, dist, {prev, target});
    return {dist, prev, seeds};
  }

  private walk(queue: FlatQueue, dist: Float64Array, {prev, target, visit}: {
    prev?: Int32Array; target?: number; visit?: (node: number, meters: number) => boolean;
  }): void {
    while (queue.length) {
      const meters = queue.peekValue()!, node = queue.pop()!;
      if (node === target) break;
      if (meters !== dist[node] || (visit && !visit(node, meters))) continue;
      for (const i of this.adjacent[node]) {
        const next = this.to[i], total = meters + this.lengths[i];
        if (total < dist[next]) {
          dist[next] = total;
          if (prev) prev[next] = i;
          queue.push(next, total);
        }
      }
    }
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

  private transfer(from: Edge, to: Edge, meters: number, walking: number, penalty: number): number {
    const samePlatform = from.toNode === to.fromNode;
    if (samePlatform && !isBoarding(from, to)) return this.model.vehicles[from.transitKind!][3];
    const owner = this.owners.get(from.toNode);
    const sameStation = samePlatform || (owner !== undefined && owner === this.owners.get(to.fromNode));
    const seconds = sameStation ? this.model.stationTransferSeconds : Math.max(this.model.minimumTransferMeters, meters) * walking;
    return seconds + this.model.vehicles[to.transitKind!][4] + penalty;
  }

  // Two RAPTOR-style scans separated by one multi-source walk give a feasible
  // upper bound. The final search can use any number of transfers.
  private rideBound(initial: Float64Array, end: Tree, walking: number, allowed: boolean[], penalty: number): number {
    const arrival = initial.slice();
    const changes = new Float64Array(this.nodes.size).fill(Infinity);
    const queue = new FlatQueue();
    const floor = Math.max(this.model.minimumTransferMeters * walking, this.model.stationTransferSeconds);
    let best = Infinity;
    for (let pass = 0; pass < 2; pass++) {
      let previous = -1;
      for (const i of this.scanOrder) {
        if (!allowed[i]) {
          previous = -1;
          continue;
        }
        const from = this.rideFrom[i], to = this.rideTo[i], edge = this.rides[i];
        const vehicle = this.model.vehicles[edge.transitKind!];
        if (pass === 1) {
          const ready = changes[from] * walking + vehicle[4];
          arrival[i] = Math.min(arrival[i], ready + this.running[i]);
        }
        if (previous >= 0 && this.rideTo[previous] === from && !isBoarding(this.rides[previous], edge)) {
          const dwell = this.model.vehicles[this.rides[previous].transitKind!][3];
          arrival[i] = Math.min(arrival[i], arrival[previous] + dwell + this.running[i]);
        }
        previous = i;
        best = Math.min(best, arrival[i] + end.dist[to] * walking);
        if (pass === 0) {
          // Charge the whole transfer allowance before walking so the estimate
          // stays feasible. The shared walking queue measures costs in meters.
          const seed = (arrival[i] + penalty + Math.max(floor, vehicle[3])) / walking;
          if (seed < changes[to]) {
            changes[to] = seed;
            queue.push(to, seed);
          }
        }
      }
      if (pass === 0) this.walk(queue, changes, {visit: (_, meters) => meters * walking < best});
    }
    return best;
  }

  // All lines are available here, with free boarding and a minimum stop delay.
  // This lower bound applies across all preferences and avoided lines.
  private lowerBound(end: Tree): Float64Array {
    const walking = this.model.walkSecondsPerMeter;
    const delay = Math.min(...Object.values(this.model.vehicles).map(v => Math.min(v[3], v[4])));
    const dist = end.dist.slice(), queue = new FlatQueue();
    for (const node of this.arrivals.keys()) if (Number.isFinite(dist[node])) queue.push(node, dist[node]);
    this.walk(queue, dist, {visit: (node, meters) => {
      // Convert ride times to walking-equivalent meters for the shared queue.
      const rest = Math.min(end.dist[node], meters + delay / walking);
      for (const i of this.arrivals.get(node) ?? []) {
        const from = this.rideFrom[i], total = rest + this.running[i] / walking;
        if (total < dist[from]) {
          dist[from] = total;
          queue.push(from, total);
        }
      }
      return true;
    }});
    return dist.map(meters => meters * walking);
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
    // A* prioritizes each ride by its cost so far plus the remaining time bound.
    const lower = this.endpoints.lower ??= this.lowerBound(end);
    const relax = (i: number, score: number, via: number) => {
      const estimate = score + lower[this.rideTo[i]];
      if (score >= cost[i] || estimate > best + EPSILON_SECONDS || !Number.isFinite(estimate)) return;
      cost[i] = score;
      parent[i] = via;
      queue.push(i, estimate);
    };
    const walkBound = start.dist.map(meters => meters * walking);
    for (const [node, departures] of this.departures) {
      const access = walkBound[node];
      if (access >= best) continue;
      for (const i of departures) {
        const score = access + this.model.vehicles[this.rides[i].transitKind!][4] + this.running[i];
        if (allowed[i]) relax(i, score, -1);
      }
    }
    const upper = queue.length ? this.rideBound(cost, end, walking, allowed, transferPenalty) : Infinity;

    const dist = new Float64Array(this.nodes.size), streets = new FlatQueue();
    const expanded = new Set<number>();
    const floor = Math.max(this.model.minimumTransferMeters * walking, this.model.stationTransferSeconds);
    while (queue.length && queue.peekValue()! <= Math.min(best, upper) + EPSILON_SECONDS) {
      const estimate = queue.peekValue()!, i = queue.pop()!;
      const score = cost[i];
      const edge = this.rides[i], node = this.rideTo[i];
      if (estimate !== score + lower[node]) continue;
      const exit = score + end.dist[node]*walking;
      if (exit < best) { best = exit; winner = i; }
      if (score >= best) continue;
      const board = (stop: number, meters: number) => {
        for (const j of this.departures.get(stop) ?? []) {
          if (!allowed[j]) continue;
          const total = score + this.transfer(edge, this.rides[j], meters, walking, transferPenalty) + this.running[j];
          relax(j, total, i);
        }
      };
      // Later arrivals can stay on their own vehicle, but cannot improve a walk.
      if (expanded.has(node)) {
        board(node, 0);
        continue;
      }
      expanded.add(node);
      const dwell = this.model.vehicles[edge.transitKind!][3];
      const cutoff = Math.min(best, upper) + EPSILON_SECONDS;
      dist.fill(Infinity);
      dist[node] = 0;
      streets.push(node, 0);
      this.walk(streets, dist, {visit: (stop, meters) => {
        const arrival = score + meters * walking;
        if (arrival + lower[stop] > cutoff) return false;
        // An earlier walk can follow the same streets. Keep zero-length station links.
        if (meters > 0 && arrival > walkBound[stop] + EPSILON_SECONDS) return false;
        walkBound[stop] = Math.min(walkBound[stop], score + Math.max(meters * walking, floor, dwell));
        board(stop, meters);
        return true;
      }});
    }
    if (!Number.isFinite(best)) return undefined;
    if (winner < 0) return join < 0 ? direct : [...this.path(start, join), ...this.exitPath(end, join)];
    const sequence: Edge[] = [];
    for (let i = winner; i >= 0; i = parent[i]) sequence.push(this.rides[i]);
    sequence.reverse();
    const steps = this.path(start, this.nodes.get(sequence[0].fromNode)!);
    for (const [i, edge] of sequence.entries()) {
      if (i && sequence[i-1].toNode !== edge.fromNode) {
        const target = this.nodes.get(edge.fromNode)!;
        steps.push(...this.path(this.tree(this.nodes.get(sequence[i-1].toNode)!, target), target));
      }
      steps.push(full(edge));
    }
    return [...steps, ...this.exitPath(end, this.nodes.get(sequence.at(-1)!.toNode)!)];
  }
}
