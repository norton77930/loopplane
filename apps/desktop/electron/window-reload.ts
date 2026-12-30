/**
 * What a reload of the window leaves behind (#180): the old page goes without releasing the
 * conversations it had open. This keeps track of them, lets go of them when the window is
 * reloaded, and remembers for the new page which run that stopped. One instance per sidecar.
 */

import { FILE_CHANGE_TOOLS } from "./file-change-tools";

/** The run a reload stopped, and what in it waited for approval. */
export type StoppedByReload = {
  session_id: string;
  waiting: "file-change" | "action" | null;
};

type Params = Record<string, unknown>;

type Run = {
  /** The person asked for the stop, so a reload that came after did not stop it. */
  stopAsked: boolean;
  /** The window was reloaded while it was going: nobody can answer it any more. */
  left: boolean;
  /** The approval nobody has answered. */
  asking: { requestId: unknown; tool: unknown } | null;
  /** Settles once the run is over and its ending is noted. */
  over: Promise<void>;
};

const OPENS = new Set(["session.createInteractive", "session.resumeInteractive"]);

function record(value: unknown): Params {
  return value !== null && typeof value === "object" ? (value as Params) : {};
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

export class WindowReload {
  /** Counts the pages this window has shown. */
  private page = 0;
  /** Openings with no reply yet; each gives the subscription it opened, or null. */
  private readonly openings = new Set<Promise<string | null>>();
  private readonly runs = new Map<string, Run>();
  /** Pending while what the last page had open is let go. */
  private lettingGo: Promise<void> | null = null;
  private stopped: StoppedByReload | null = null;

  constructor(private readonly release: (subscriptionId: string) => Promise<unknown>) {}

  /**
   * What an opening has to wait for: the sidecar has one open conversation at a time, and the
   * old page's is still held until its run has ended. Null when it can go now; gives false
   * when the page that asked was reloaded meanwhile.
   */
  turnToOpen(method: string): Promise<boolean> | null {
    if (this.lettingGo === null || !OPENS.has(method)) return null;
    const page = this.page;
    return this.lettingGo.then(() => page === this.page);
  }

  /** A request of the page went out. */
  sent(method: string, params: Params, reply: Promise<unknown>): void {
    if (OPENS.has(method)) {
      const opening = reply.then(
        (result) => text(record(result).subscription_id),
        () => null,
      );
      this.openings.add(opening);
      void opening.then(() => this.openings.delete(opening));
      return;
    }
    const subscriptionId = text(params.subscription_id);
    if (subscriptionId === null) return;
    const run = this.runs.get(subscriptionId);
    if (method === "interaction.submit" && !run) this.started(subscriptionId, reply);
    else if (method === "interaction.cancel" && run) run.stopAsked = true;
    else if (method === "interaction.answerApproval" && run?.asking?.requestId === params.request_id) {
      run!.asking = null;
    }
  }

  private started(subscriptionId: string, reply: Promise<unknown>): void {
    const run: Run = { stopAsked: false, left: false, asking: null, over: Promise.resolve() };
    run.over = reply.then(
      (result) => {
        this.runs.delete(subscriptionId);
        const { session_id, termination_reason } = record(result);
        const sessionId = text(session_id);
        // A run that ended by itself, or was refused, was not stopped by the reload.
        if (!run.left || run.stopAsked || termination_reason !== "cancelled" || sessionId === null) return;
        const tool = run.asking?.tool;
        this.stopped = {
          session_id: sessionId,
          waiting: run.asking === null ? null : FILE_CHANGE_TOOLS.has(String(tool)) ? "file-change" : "action",
        };
      },
      () => {
        this.runs.delete(subscriptionId);
      },
    );
    this.runs.set(subscriptionId, run);
  }

  /** A `runtime.event` came in. */
  noticed(params: Params): void {
    const run = this.runs.get(String(params.subscription_id));
    if (!run) return;
    const event = record(params.event);
    const payload = record(event.payload);
    if (event.type === "approval-requested") {
      run.asking = { requestId: payload.request_id, tool: payload.tool_name };
    } else if (
      event.type === "approval-resolved" &&
      // After the reload it is the cancelled run that denies it, not an answer.
      !run.left &&
      run.asking?.requestId === payload.request_id
    ) {
      run.asking = null;
    }
  }

  /** The window is loading a new page: let go of `open`, and of what is still being opened. */
  reloaded(open: readonly string[]): void {
    this.page += 1;
    for (const run of this.runs.values()) run.left = true;
    const lettingGo: Promise<void> = Promise.allSettled([
      this.lettingGo,
      ...open.map((subscriptionId) => this.release(subscriptionId)),
      ...[...this.openings].map(async (opening) => {
        const subscriptionId = await opening;
        if (subscriptionId !== null) await this.release(subscriptionId);
      }),
      ...[...this.runs.values()].map((run) => run.over),
    ]).then(() => {
      if (this.lettingGo === lettingGo) this.lettingGo = null;
    });
    this.lettingGo = lettingGo;
  }

  /**
   * The run a reload stopped, once, after its conversation was let go. A page that is reloaded
   * while it waits gets null and leaves the answer to the next one.
   */
  async take(): Promise<StoppedByReload | null> {
    const page = this.page;
    await this.lettingGo;
    if (page !== this.page) return null;
    const { stopped } = this;
    this.stopped = null;
    return stopped;
  }
}
