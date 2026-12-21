import {prepareDrivingRoutes, type RoutePaints} from './route-geometry';
import {Router} from './router';
import {RoutingError} from './types';
import type {DrivingCandidate, DrivingPreferences, Identity, NavigationPackage, RoutingProfile, Snap, SnapTarget, XYZ} from './types';

let router: Router | null = null;
let epoch = -1;
self.addEventListener('message', async (event: MessageEvent) => {
  const message = event.data as Identity & DrivingPreferences & {type: string; data?: NavigationPackage;
    position?: XYZ; target?: SnapTarget; origin?: Snap; destination?: Snap; profile?: RoutingProfile;
    excludedModes?: string[]; candidates?: DrivingCandidate[]; paints?: RoutePaints};
  const identity: Identity = {requestId: message.requestId, documentEpoch: message.documentEpoch,
    snapshotId: message.snapshotId, graphRevision: message.graphRevision, costRevision: message.costRevision};
  try {
    let result: unknown;
    if (message.type === 'routingInit') {
      if (!message.data) throw new RoutingError('DATA_INCOMPLETE');
      router = new Router(message.data); epoch = message.documentEpoch;
    } else {
      if (!router || epoch !== message.documentEpoch || router.data.snapshotId !== message.snapshotId
          || router.data.graphRevision !== message.graphRevision || router.data.costRevision !== message.costRevision)
        throw new RoutingError('STALE_QUERY');
      if (message.type === 'snapQuery' && message.position) result = router.snap(message.position, message.profile, message.target, message);
      else if (message.type === 'drivingCandidatesQuery' && message.origin && message.destination)
        result = router.drivingCandidates(message.origin, message.destination, message);
      else if (message.type === 'prepareDrivingRoutes' && message.candidates && message.paints)
        result = prepareDrivingRoutes(router.data, message.candidates, message.paints);
      else if (message.type === 'transitCandidatesQuery' && message.origin && message.destination)
        result = await router.candidates(message.origin, message.destination, new Set(message.excludedModes));
      else throw new RoutingError('INVALID_QUERY');
    }
    self.postMessage({...identity, status: 'ok', result});
  } catch (error) {
    self.postMessage({...identity, status: 'error',
      code: error instanceof RoutingError ? error.code : 'WORKER_FAILED',
      detail: error instanceof Error ? error.message : String(error)});
  }
});
