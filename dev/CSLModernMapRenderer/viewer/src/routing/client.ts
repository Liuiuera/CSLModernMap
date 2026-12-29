import {edgesById} from './geometry';
import type {DrivingGeometry, RoutePaints} from './route-geometry';
import type {NavigationRoadStyle} from './route-layers';
import RoutingWorker from './worker?worker&inline';
import {RoutingError} from './types';
import type {DrivingCandidate, DrivingPreferences, Identity, NavigationPackage, RoutingProfile, Snap, SnapTarget, TransitCandidate, XYZ} from './types';

type Pending = {type: string; resolve(value: unknown): void; reject(reason: Error): void; timer: number};

export class RoutingClient {
  private worker: Worker | null = null;
  private readonly pending = new Map<number, Pending>();
  private requestId = 0;
  get initialized(): boolean {
    return this.ready !== null && ![...this.pending.values()].some(request => request.type === 'routingInit');
  }
  private ready: Promise<unknown> | null = null;

  constructor(readonly data: NavigationPackage, readonly epoch: number) {}

  private send(type: string, payload: Record<string, unknown>, timeout = 5000): Promise<unknown> {
    const requestId = ++this.requestId;
    const identity: Identity = {requestId, documentEpoch: this.epoch, snapshotId: this.data.snapshotId,
      graphRevision: this.data.graphRevision, costRevision: this.data.costRevision};
    return new Promise((resolve, reject) => {
      const timer = window.setTimeout(() => this.stop(new RoutingError('QUERY_TIMEOUT')), timeout);
      this.pending.set(requestId, {type, resolve, reject, timer});
      try { this.worker!.postMessage({...identity, type, ...payload}); }
      catch (error) { this.stop(new RoutingError('WORKER_FAILED', String(error))); }
    });
  }

  async initialize(): Promise<void> {
    if (!this.ready) {
      try { this.worker = new RoutingWorker(); }
      catch (error) { throw new RoutingError('WORKER_FAILED', String(error)); }
      this.worker.onerror = event => { event.preventDefault(); this.stop(new RoutingError('WORKER_FAILED', event.message)); };
      this.worker.onmessageerror = () => this.stop(new RoutingError('WORKER_FAILED'));
      this.worker.onmessage = event => {
        const message = event.data as Identity & {status: string; result?: unknown; code?: string; detail?: string};
        const pending = this.pending.get(message.requestId);
        if (!pending) return;
        if (message.documentEpoch !== this.epoch || message.snapshotId !== this.data.snapshotId
            || message.graphRevision !== this.data.graphRevision || message.costRevision !== this.data.costRevision) {
          this.stop(new RoutingError('STALE_QUERY')); return;
        }
        this.pending.delete(message.requestId); window.clearTimeout(pending.timer);
        if (message.status === 'ok') pending.resolve(message.result);
        else pending.reject(new RoutingError(message.code ?? 'WORKER_FAILED', message.detail));
      };
      this.ready = this.send('routingInit', {data: this.data}, 15000);
    }
    const ready = this.ready;
    try { await ready; }
    catch (error) {
      if (this.ready === ready) this.stop();
      throw error;
    }
  }

  async snap(position: XYZ, profile: RoutingProfile = 'car-shortest', target?: SnapTarget, preferences: DrivingPreferences = {}): Promise<Snap[]> {
    await this.initialize();
    return await this.send('snapQuery', {...preferences, position, profile, target}) as Snap[];
  }

  async drivingCandidates(origin: Snap, destination: Snap, preferences: DrivingPreferences = {}): Promise<DrivingCandidate[]> {
    await this.initialize();
    return await this.send('drivingCandidatesQuery', {...preferences, origin, destination}, 20000) as DrivingCandidate[];
  }

  async prepareDrivingRoutes(candidates: DrivingCandidate[], style: NavigationRoadStyle): Promise<DrivingGeometry[]> {
    await this.initialize();
    // Worker 已持有路网，只传候选路线涉及的道路样式。
    const edges = edgesById(this.data.edges), paints: RoutePaints = new Map();
    for (const {route} of candidates) for (const {edgeId} of route.traversals) {
      if (paints.has(edgeId)) continue;
      const edge = edges.get(edgeId)!;
      paints.set(edgeId, {properties: style.properties(edge), width: style.widthMeters(edge)});
    }
    return await this.send('prepareDrivingRoutes', {candidates, paints}, 20000) as DrivingGeometry[];
  }

  cancel(): void {
    if ([...this.pending.values()].some(request => request.type !== 'routingInit')) this.stop();
  }

  async candidates(origin: Snap, destination: Snap, excludedModes: readonly string[] = []): Promise<TransitCandidate[]> {
    await this.initialize();
    return await this.send('transitCandidatesQuery', {origin, destination, excludedModes}, 20000) as TransitCandidate[];
  }

  stop(error = new RoutingError('CANCELLED')): void {
    this.worker?.terminate(); this.worker = null; this.ready = null;
    for (const pending of this.pending.values()) {
      window.clearTimeout(pending.timer); pending.reject(error);
    }
    this.pending.clear();
  }
}
