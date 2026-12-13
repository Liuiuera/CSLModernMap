using System;
using System.Collections;
using System.Threading;
using ColossalFramework;

namespace CSLModernMap.Exporter
{
    internal sealed class SimulationCaptureGate
    {
        private readonly object sync = new object();
        private bool released;
        private Action<bool> setForcedPause;
        internal volatile bool Ready;
        internal bool PreviousPause { get; private set; }

        internal void Begin()
        {
            SimulationManager simulation = Singleton<SimulationManager>.instance;
            PreviousPause = simulation.SimulationPaused;
            if (PreviousPause || simulation.ForcedSimulationPaused) Ready = true;
            else simulation.AddAction(PauseAfterStep(simulation));
        }

        private IEnumerator PauseAfterStep(SimulationManager simulation)
        {
            Hold(value => simulation.ForcedSimulationPaused = value);
            yield break;
        }

        internal void Hold(Action<bool> setPause)
        {
            lock (sync)
            {
                if (released) return;
                setPause(true);
                setForcedPause = setPause;
                Ready = true;
                while (!released) Monitor.Wait(sync);
            }
        }

        internal void Release()
        {
            lock (sync)
            {
                released = true;
                if (setForcedPause == null) return;
                setForcedPause(false);
                setForcedPause = null;
                Monitor.Pulse(sync);
            }
        }
    }
}
