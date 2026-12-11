// A clock the capture holds still, so a captured run reads the same every time (issue #74).
//
// The app measures a tool's and a run's elapsed time from when events arrive. A scripted run
// plays in a fraction of a second, so the capture stops `Date.now` at the moment the page
// starts and moves it only where a state asks (an `advance` step in the run), which is how
// "47 s into a 2-minute limit" is drawn without waiting 47 seconds.

const real = Date.now.bind(Date);
let installed = false;
let base = 0;
let offset = 0;

/** Hold the clock where it is now. Safe to call again. */
export function installClock(): void {
  if (installed) return;
  installed = true;
  base = real();
  Date.now = () => base + offset;
}

/** Move the held clock forward. Before `installClock` it does nothing. */
export function advanceClock(ms: number): void {
  if (installed) offset += ms;
}

/** The event a run uses to say "this much time passes here"; the player turns it into `advanceClock`. */
export const ADVANCE = "capture-advance";
