import type {ControlIcon} from '../control-icons';
import type {Maneuver} from './types';

export const maneuverIcons = {
  depart: 'depart', continue: 'straight', left: 'turn-left', right: 'turn-right',
  uTurn: 'turn-around', arrive: 'arrive',
} satisfies Record<Maneuver['kind'], ControlIcon>;
