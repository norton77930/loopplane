/**
 * Typed Desktop RPC adapter (078 T030/T044).
 *
 * Speaks only through `window.loopplaneDesktop` (or an injected double). Never
 * sends raw JSON-RPC envelopes, request IDs, or mutation IDs from the renderer.
 */

import type { RawEvent } from "@web/api/types";

import type { LoopPlaneDesktopApi, StoppedByReload } from "./global";

/** Injected facade shape used by tests and production preload. */
export type DesktopApi = Pick<
  LoopPlaneDesktopApi,
  | "app"
  | "sessions"
  | "interaction"
  | "projects"
  | "workspaces"
  | "inspection"
  | "agentControls"
  | "capabilities"
>;

export type DesktopBridge = DesktopApi;

export type SessionSummaryView = {
  session_id: string;
  title?: string | null;
  starred?: boolean;
  principal_id?: string | null;
};

export type ProjectView = {
  id: string;
  label: string;
  workspace_id?: string | null;
  session_ids?: string[];
};

export type WorkspaceView = {
  id: string;
  label: string;
  availability: string;
  actions?: string[];
};

/** One `workspace.probe` entry: carries no path and no label (096). */
export type WorkspacePresence = {
  id: string;
  present: boolean;
};

type InteractionPush = {
  method?: string;
  params?: {
    event?: string | RawEvent;
    reason?: string;
    notification_seq?: number;
    subscription_id?: string;
    session_id?: string;
    [key: string]: unknown;
  };
};

function asRawEvent(value: unknown): RawEvent | null {
  if (!value || typeof value !== "object") return null;
  const rec = value as { type?: unknown };
  if (typeof rec.type !== "string") return null;
  return value as RawEvent;
}

function parseNotificationEvent(
  params: InteractionPush["params"],
): RawEvent | null {
  if (!params) return null;
  return asRawEvent(params.event);
}

/**
 * Renderer transport: sessions/projects/workspaces + interactive run.
 * No protocol IDs or absolute paths in the renderer surface.
 */
export class SidecarTransport {
  private subscriptionId: string | null = null;
  private sessionId: string | null = null;
  /** The current subscription already delivered a run's runtime.outcome. */
  private subscriptionSettled = false;
  /**
   * The folder the current subscription was opened with. The runtime fixes a
   * conversation's tools when its subscription opens (#87).
   */
  private subscriptionWorkspaceId: string | null = null;
  /**
   * The current subscription's conversation is stored by the runtime: it was
   * resumed, or a run on it was accepted. One opened by createInteractive whose
   * first message was refused never ran, so there is nothing to resume (#87).
   */
  private subscriptionStored = false;
  private unsubscribePush: (() => void) | null = null;
  private readonly subscriptionListeners = new Set<(fileChangesGranted: boolean) => void>();
  /** The subscription this opening of the conversation began with; a follow-up run keeps it. */
  private openedAs: string | null = null;
  private disposed = false;
  /** Renderer-only unsent composer text — never persisted via API. */
  private transientDraft = "";

  constructor(private readonly api: DesktopApi) {}

  get activeSubscriptionId(): string | null {
    return this.subscriptionId;
  }

  get activeSessionId(): string | null {
    return this.sessionId;
  }

  /** The folder the current subscription was opened with, when it was opened with one. */
  get activeWorkspaceId(): string | null {
    return this.subscriptionWorkspaceId;
  }

  /**
   * Stays the same while this transport speaks to one opening of a conversation, whatever
   * subscriptions its follow-up runs move to.
   */
  get activeOpening(): string | null {
    return this.openedAs;
  }

  /**
   * Told each time the subscription this transport speaks to changes, with what the runtime
   * says of the file-change grant on the new one (ADR 0031). It is off unless a follow-up's
   * reply says that it was handed over.
   */
  onSubscriptionChange(listener: (fileChangesGranted: boolean) => void): () => void {
    this.subscriptionListeners.add(listener);
    return () => this.subscriptionListeners.delete(listener);
  }

  private moveTo(subscriptionId: string | null, followUp?: { fileChangesGranted: boolean }): void {
    if (subscriptionId === this.subscriptionId) return;
    this.subscriptionId = subscriptionId;
    if (!followUp) this.openedAs = subscriptionId;
    for (const listener of this.subscriptionListeners) listener(followUp?.fileChangesGranted ?? false);
  }

  get draft(): string {
    return this.transientDraft;
  }

  setDraft(text: string): void {
    this.transientDraft = text;
  }

  clearDraft(): void {
    this.transientDraft = "";
  }

  async status(): Promise<{ ready?: boolean; [key: string]: unknown }> {
    if (this.disposed) return { ready: false };
    return this.api.app.status();
  }

  // --- Sessions (non-interactive) ---

  async listSessions(query?: string): Promise<SessionSummaryView[]> {
    const result = await this.api.sessions.list(
      query ? { query } : undefined,
    );
    const sessions = (result as { sessions?: unknown }).sessions;
    return Array.isArray(sessions)
      ? (sessions as SessionSummaryView[])
      : [];
  }

  async sessionHistory(sessionId: string): Promise<unknown> {
    return this.api.sessions.history(sessionId);
  }

  /** The run that a reload of the window stopped, once; null when there is none (#180). */
  async takeStoppedByReload(): Promise<StoppedByReload | null> {
    const stopped = await this.api.sessions.takeStoppedByReload?.();
    if (typeof stopped?.session_id !== "string" || !stopped.session_id) return null;
    const { session_id, waiting } = stopped;
    return { session_id, waiting: waiting === "file-change" || waiting === "action" ? waiting : null };
  }

  async renameSession(sessionId: string, title: string): Promise<unknown> {
    return this.api.sessions.rename(sessionId, title);
  }

  async setSessionStarred(
    sessionId: string,
    starred: boolean,
  ): Promise<unknown> {
    return this.api.sessions.setStarred(sessionId, starred);
  }

  async deleteSession(
    sessionId: string,
    confirmation: unknown = true,
  ): Promise<unknown> {
    return this.api.sessions.delete(sessionId, confirmation);
  }

  async forkSession(
    sessionId: string,
    confirmation: unknown = true,
    sourceSequence = 0,
  ): Promise<unknown> {
    return this.api.sessions.fork(sessionId, confirmation, sourceSequence);
  }

  // --- Projects ---

  async listProjects(): Promise<ProjectView[]> {
    const result = await this.api.projects.list();
    const projects = (result as { projects?: unknown }).projects;
    return Array.isArray(projects) ? (projects as ProjectView[]) : [];
  }

  async createProject(label: string): Promise<unknown> {
    return this.api.projects.create({ label });
  }

  async renameProject(projectId: string, label: string): Promise<unknown> {
    return this.api.projects.rename(projectId, label);
  }

  async removeProject(projectId: string): Promise<unknown> {
    return this.api.projects.remove(projectId);
  }

  async assignSessionToProject(
    projectId: string | null,
    sessionId: string,
  ): Promise<unknown> {
    return this.api.projects.assignSession(projectId, sessionId);
  }

  // --- Workspaces (safe projections only) ---

  async listWorkspaces(): Promise<WorkspaceView[]> {
    const result = await this.api.workspaces.list();
    const workspaces = (result as { workspaces?: unknown }).workspaces;
    return Array.isArray(workspaces) ? (workspaces as WorkspaceView[]) : [];
  }

  async chooseAndBindWorkspace(): Promise<unknown> {
    return this.api.workspaces.chooseAndBind();
  }

  async chooseAndRelinkWorkspace(workspaceId: string): Promise<unknown> {
    return this.api.workspaces.chooseAndRelink(workspaceId);
  }

  async removeWorkspace(workspaceId: string): Promise<unknown> {
    return this.api.workspaces.remove(workspaceId);
  }

  async revalidateWorkspace(workspaceId: string): Promise<unknown> {
    return this.api.workspaces.revalidate(workspaceId);
  }

  /** Read-only presence check per folder reference (096); never throws a list shape. */
  async probeWorkspaces(): Promise<WorkspacePresence[]> {
    const result = await this.api.workspaces.probe();
    const workspaces = (result as { workspaces?: unknown }).workspaces;
    return Array.isArray(workspaces) ? (workspaces as WorkspacePresence[]) : [];
  }

  /** Resume an existing durable session into the single interactive lease. */
  async resume(sessionId: string, workspaceId?: string): Promise<void> {
    if (this.disposed) throw new Error("transport disposed");
    if (this.subscriptionId) await this.release();
    const handle = await this.api.sessions.resumeInteractive({
      sessionId,
      workspaceId,
    });
    this.sessionId = handle.session_id;
    this.subscriptionSettled = false;
    this.subscriptionWorkspaceId = workspaceId ?? null;
    this.subscriptionStored = true;
    this.moveTo(handle.subscription_id);
  }

  /**
   * Reopen the open conversation for its next run. The runtime opens the new subscription in
   * place of the current one, and decides whether the file-change grant goes along (ADR 0031
   * D3). When it cannot, the current one is let go: a refusal leaves it open there, and it
   * would block the next opening.
   */
  private async followUp(subscriptionId: string, sessionId: string, workspaceId?: string): Promise<void> {
    let handle: Awaited<ReturnType<DesktopApi["sessions"]["resumeInteractive"]>>;
    try {
      handle = await this.api.sessions.resumeInteractive({
        sessionId,
        workspaceId,
        continuesSubscriptionId: subscriptionId,
      });
    } catch (error) {
      await this.release();
      throw error;
    }
    this.sessionId = handle.session_id;
    this.subscriptionSettled = false;
    this.subscriptionWorkspaceId = workspaceId ?? null;
    this.subscriptionStored = true;
    this.moveTo(handle.subscription_id, { fileChangesGranted: handle.file_changes_granted === true });
  }

  async *run(
    prompt: string,
    options: { workspaceId?: string; permissionMode?: string } = {},
  ): AsyncGenerator<RawEvent> {
    if (this.disposed) throw new Error("transport disposed");
    if (
      this.subscriptionId &&
      this.sessionId &&
      (this.subscriptionSettled ||
        this.subscriptionWorkspaceId !== (options.workspaceId ?? null))
    ) {
      // Main ends a subscription's event stream at its runtime.outcome and
      // fails the connection on any later event for it, so a follow-up run
      // reopens the same session on a fresh subscription. A subscription
      // opened with another folder, or none, offers that folder's tools only,
      // so it is reopened with the folder this run asks for (#87). A
      // conversation that never ran is not stored: it is opened anew instead.
      if (this.subscriptionStored) {
        await this.followUp(this.subscriptionId, this.sessionId, options.workspaceId);
      } else {
        await this.release();
      }
    }
    if (!this.subscriptionId) {
      const handle = await this.api.sessions.createInteractive({
        workspaceId: options.workspaceId,
      });
      this.sessionId = handle.session_id;
      this.subscriptionSettled = false;
      this.subscriptionWorkspaceId = options.workspaceId ?? null;
      this.subscriptionStored = false;
      this.moveTo(handle.subscription_id);
    }

    const queue: RawEvent[] = [];
    let done = false;
    let terminalEventSeen = false;
    const submitFailure: { error?: unknown } = {};
    let wake: (() => void) | null = null;
    const wakeUp = () => {
      wake?.();
      wake = null;
    };

    const subscriptionId = this.subscriptionId!;
    this.unsubscribePush?.();
    this.unsubscribePush = this.api.interaction.subscribe(
      subscriptionId,
      (payload: unknown) => {
        const push = payload as InteractionPush;
        if (push?.method === "runtime.event") {
          const event = parseNotificationEvent(push.params);
          if (event) {
            this.subscriptionStored = true;
            if (event.type === "run-terminated") terminalEventSeen = true;
            queue.push(event);
            wakeUp();
          }
          return;
        }
        if (push?.method === "runtime.outcome") {
          this.subscriptionSettled = true;
          this.subscriptionStored = true;
          done = true;
          wakeUp();
        }
      },
    );

    try {
      this.clearDraft();
      const submitResult = this.api.interaction.submit(subscriptionId, {
        prompt,
        ...(options.permissionMode === undefined
          ? {}
          : { permissionMode: options.permissionMode }),
      });

      const submitDone = submitResult.then(
        (result) => {
          // The sidecar emits runtime.outcome before it answers submit.
          this.subscriptionSettled = true;
          this.subscriptionStored = true;
          done = true;
          if (
            result &&
            typeof result === "object" &&
            "termination_reason" in result &&
            !terminalEventSeen
          ) {
            queue.push({
              type: "run-terminated",
              payload: {
                reason: String(
                  (result as { termination_reason?: string })
                    .termination_reason ?? "natural-completion",
                ),
                turns_taken: Number(
                  (result as { turns_taken?: number }).turns_taken ?? 0,
                ),
              },
            } as RawEvent);
          }
          wakeUp();
          return result;
        },
        (error: unknown) => {
          submitFailure.error = error;
          done = true;
          wakeUp();
        },
      );

      // Word on the grant of a subscription that has been let go is not passed on.
      const current = (event: RawEvent) => event.type !== "approval-resolved" || this.subscriptionId === subscriptionId;

      for (;;) {
        while (queue.length > 0) {
          const event = queue.shift();
          if (event && current(event)) yield event;
        }
        if (done && queue.length === 0) {
          await submitDone;
          if ("error" in submitFailure) throw submitFailure.error;
          while (queue.length > 0) {
            const event = queue.shift();
            if (event && current(event)) yield event;
          }
          return;
        }
        await new Promise<void>((resolve) => {
          wake = resolve;
        });
      }
    } finally {
      this.unsubscribePush?.();
      this.unsubscribePush = null;
    }
  }

  /**
   * Forget the conversation handle of a local runtime that stopped (#58). The
   * runtime that replaces it never issued that handle, so there is nothing to
   * release; the next run reopens the conversation on the new runtime.
   */
  resetConnection(): void {
    this.sessionId = null;
    this.subscriptionSettled = false;
    this.subscriptionWorkspaceId = null;
    this.subscriptionStored = false;
    this.unsubscribePush?.();
    this.unsubscribePush = null;
    this.moveTo(null);
  }

  async release(): Promise<void> {
    if (!this.subscriptionId) return;
    const id = this.subscriptionId;
    this.sessionId = null;
    this.subscriptionSettled = false;
    this.subscriptionWorkspaceId = null;
    this.subscriptionStored = false;
    this.unsubscribePush?.();
    this.unsubscribePush = null;
    this.moveTo(null);
    try {
      await this.api.sessions.releaseInteractive(id);
    } catch {
      /* best-effort */
    }
  }

  async dispose(): Promise<void> {
    if (this.disposed) return;
    this.disposed = true;
    this.transientDraft = "";
    this.unsubscribePush?.();
    this.unsubscribePush = null;
    await this.release();
  }

  /** `session` on a file change gives the conversation's file-change grant (ADR 0031 D2). */
  answerApproval(requestId: string, allow: boolean, scope: "once" | "session" = "once"): void {
    if (this.disposed || !this.subscriptionId) return;
    void this.api.interaction.answerApproval(this.subscriptionId, requestId, {
      allow,
      scope,
    });
  }

  /** Take the file-change grant back. Resolves only when the runtime says it is off. */
  async revokeFileChangeGrant(): Promise<void> {
    if (this.disposed || !this.subscriptionId) throw new Error("no open conversation");
    const reply = await this.api.interaction.revokeFileChangeGrant(this.subscriptionId);
    if ((reply as { file_changes_granted?: unknown } | null)?.file_changes_granted !== false) {
      throw new Error("the file-change grant was not confirmed off");
    }
  }

  answerQuestion(requestId: string, answers: string[]): void {
    if (this.disposed || !this.subscriptionId) return;
    void this.api.interaction.answerQuestion(this.subscriptionId, requestId, {
      answers,
    });
  }

  cancel(): void {
    if (this.disposed || !this.subscriptionId) return;
    void this.api.interaction.cancel(this.subscriptionId);
  }
}

export function getDesktopApi(): DesktopApi | null {
  if (typeof window === "undefined") return null;
  return window.loopplaneDesktop ?? null;
}

export function createTransportFromWindow(): SidecarTransport | null {
  const api = getDesktopApi();
  return api ? new SidecarTransport(api) : null;
}
