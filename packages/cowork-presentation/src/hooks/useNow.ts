import { useEffect, useState } from "react";

/** The current time, ticking each second while something is running. */
export function useNow(running: boolean, fixed?: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running || fixed !== undefined) return undefined;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running, fixed]);
  return fixed ?? now;
}

/** 0:49, or 1:02:03 past the hour. */
export function clock(ms: number): string {
  const total = Math.floor(ms / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = String(total % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}` : `${minutes}:${seconds}`;
}
