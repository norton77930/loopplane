// The single seam between the UI and the unit-011 web/API host (R1; api-client.md).
// fetch is injectable so tests run the full client against a stubbed network.

import { streamEvents } from "./events";
import { RestSessionTransport } from "./restTransport";
import type { SessionTransport, SubmitOptions } from "./transport";
import type {
  AgentControlProjection,
  BulkDeleteRequest,
  McpServerView,
  CapabilityOperationResult,
  McpConfiguration,
  McpConfigurationWriteRequest,
  McpMutationResponse,
  MemoryEntryView,
  MemoryCapability,
  MonthlyCostView,
  MemoryCapabilityDetail,
  MemoryMutationResponse,
  MemoryWriteRequest,
  BulkDeleteResult,
  ForkSessionRequest,
  ManagedSchedule,
  ModelDefaultMutationResponse,
  ManagedSkill,
  ManagedSkillDetail,
  CapabilitySettingsStatus,
  SkillMutationResponse,
  SkillWriteRequest,
  ModelInfo,
  ModelDefault,
  OpenedSession,
  RawEvent,
  ReopenedSession,
  ScheduleMutationResponse,
  ScheduleWriteRequest,
  SessionCostView,
  SessionMessagesView,
  SessionSummary,
  SkillsResponse,
  ToolView,
  SessionContextView,
  UploadResult,
  WorkspaceContext,
  WorkspaceContextMutationResponse,
  WorkspaceContextWriteRequest,
} from "./types";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    /** The parsed JSON body of the failed response, when it had one. */
    public readonly body?: unknown,
  ) {
    super(`api error ${status}`);
    this.name = "ApiError";
  }
}

/** The reason (and, for 413, the limit) is in the body; an unreadable one is no reason to hide the status. */
async function failed(res: Response): Promise<ApiError> {
  const body: unknown = await res.json().catch(() => undefined);
  return new ApiError(res.status, body);
}

export interface ClientOptions {
  baseUrl?: string;
  authHeader?: string;
  fetch?: typeof fetch;
}

export interface ApprovalDecision {
  allow: boolean;
  scope?: "once" | "session";
  reason?: string;
}

export function createRestSessionTransport(client: ApiClient): SessionTransport {
  return new RestSessionTransport(client);
}

export class ApiClient {
  private readonly base: string;
  private readonly headers: Record<string, string>;
  private readonly fetchFn: typeof fetch;

  constructor(opts: ClientOptions = {}) {
    this.base = opts.baseUrl ?? "";
    this.headers = {
      "content-type": "application/json",
      ...(opts.authHeader ? { authorization: opts.authHeader } : {}),
    };
    // Never store the global `fetch` as a property: browsers reject it when it is
    // called with the client as its receiver ("Illegal invocation").
    this.fetchFn = opts.fetch ?? ((input, init) => fetch(input, init));
  }

  async *streamRun(prompt: string): AsyncGenerator<RawEvent> {
    const res = await this.fetchFn(`${this.base}/v1/runs/events`, {
      method: "POST",
      headers: this.headers,
      body: JSON.stringify({ prompt }),
    });
    if (!res.ok || !res.body) throw new ApiError(res.status);
    yield* streamEvents(res.body);
  }

  async openSession(model?: string): Promise<OpenedSession> {
    const suffix = model ? `?model=${encodeURIComponent(model)}` : "";
    return this.json(`/v1/sessions${suffix}`, { method: "POST" });
  }

  /** Make an earlier conversation take messages again; the server answers within seconds, not at once. */
  async reopenSession(id: string): Promise<ReopenedSession> {
    return this.json(`/v1/sessions/${encodeURIComponent(id)}/open`, { method: "POST" });
  }

  async listModels(): Promise<ModelInfo[]> {
    return this.json("/v1/models");
  }

  async uploadFile(file: File): Promise<UploadResult> {
    const res = await this.fetchFn(
      `${this.base}/v1/uploads?name=${encodeURIComponent(file.name)}`,
      {
        method: "POST",
        headers: { ...this.headers, "content-type": "application/octet-stream" },
        body: file,
      },
    );
    if (!res.ok) throw await failed(res);
    return (await res.json()) as UploadResult;
  }

  async *streamSession(id: string, signal?: AbortSignal): AsyncGenerator<RawEvent> {
    const res = await this.fetchFn(`${this.base}/v1/sessions/${id}/events`, {
      headers: this.headers,
      ...(signal ? { signal } : {}),
    });
    if (!res.ok || !res.body) throw new ApiError(res.status);
    yield* streamEvents(res.body);
  }

  async submit(
    id: string,
    prompt: string,
    options: SubmitOptions = {},
  ): Promise<unknown> {
    return this.json(`/v1/sessions/${id}/submit`, {
      method: "POST",
      body: JSON.stringify({
        prompt,
        ...(options.permissionMode
          ? { permission_mode: options.permissionMode }
          : {}),
        ...(options.uploads?.length ? { uploads: options.uploads } : {}),
      }),
    });
  }

  async answerApproval(
    id: string,
    requestId: string,
    decision: ApprovalDecision,
  ): Promise<void> {
    await this.json(`/v1/sessions/${id}/approvals/${requestId}`, {
      method: "POST",
      body: JSON.stringify(decision),
    });
  }

  async answerQuestion(
    id: string,
    requestId: string,
    answers: string[],
  ): Promise<void> {
    await this.json(`/v1/sessions/${id}/questions/${requestId}`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    });
  }

  async cancel(id: string): Promise<void> {
    await this.json(`/v1/sessions/${id}/cancel`, { method: "POST" });
  }

  async listSessions(): Promise<SessionSummary[]> {
    return this.json("/v1/sessions");
  }

  /** What was said in a conversation, from its records; the server does not open it for this. */
  async messages(id: string): Promise<SessionMessagesView> {
    return this.json(`/v1/sessions/${id}/messages`);
  }

  async getAgentControls(id: string): Promise<AgentControlProjection> {
    return this.json(`/v1/sessions/${id}/agent-controls`);
  }

  async getSessionCost(id: string): Promise<SessionCostView> {
    return this.json(`/v1/sessions/${id}/cost`);
  }

  async getMonthlyCost(): Promise<MonthlyCostView> {
    return this.json("/v1/cost/monthly");
  }

  // 030 — session management.
  async renameSession(id: string, title: string): Promise<void> {
    await this.json(`/v1/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
  }

  async deleteSession(id: string): Promise<void> {
    await this.json(`/v1/sessions/${id}`, { method: "DELETE" });
  }

  async starSession(id: string): Promise<void> {
    await this.json(`/v1/sessions/${id}/star`, { method: "POST" });
  }

  async unstarSession(id: string): Promise<void> {
    await this.json(`/v1/sessions/${id}/star`, { method: "DELETE" });
  }

  async searchSessions(query: string): Promise<SessionSummary[]> {
    return this.json(`/v1/sessions/search?q=${encodeURIComponent(query)}`);
  }

  async forkSession(
    id: string,
    request: ForkSessionRequest,
  ): Promise<OpenedSession> {
    return this.json(`/v1/sessions/${id}/fork`, {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  async bulkDeleteSessions(ids: string[]): Promise<BulkDeleteResult> {
    const request: BulkDeleteRequest = { session_ids: ids, confirm: true };
    return this.json("/v1/sessions/bulk-delete", {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  // 027 — read-only inspection (metadata-only).
  async inspectSkills(): Promise<SkillsResponse> {
    return this.json("/v1/inspect/skills");
  }

  async inspectTools(): Promise<ToolView[]> {
    return this.json("/v1/inspect/tools");
  }

  async inspectMcp(): Promise<McpServerView[]> {
    return this.json("/v1/inspect/mcp");
  }

  async inspectMemory(query?: string): Promise<MemoryEntryView[]> {
    const suffix = query ? `?q=${encodeURIComponent(query)}` : "";
    return this.json(`/v1/inspect/memory${suffix}`);
  }

  // 075 — capability management foundation.
  async getCapabilitySettings(): Promise<CapabilitySettingsStatus> {
    return this.json("/v1/capabilities/settings");
  }

  async listMemoryEntries(): Promise<MemoryCapability[]> {
    return this.json("/v1/capabilities/memory");
  }

  async getMemoryEntry(id: string): Promise<MemoryCapabilityDetail> {
    return this.json(`/v1/capabilities/memory/${encodeURIComponent(id)}`);
  }

  async writeMemoryEntry(
    request: MemoryWriteRequest,
  ): Promise<MemoryMutationResponse> {
    return this.json("/v1/capabilities/memory", {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  async deleteMemoryEntry(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/memory/${encodeURIComponent(id)}?confirm=true`,
      { method: "DELETE" },
    );
  }

  async listManagedSkills(): Promise<ManagedSkill[]> {
    return this.json("/v1/capabilities/skills");
  }

  async getManagedSkill(id: string): Promise<ManagedSkillDetail> {
    return this.json(`/v1/capabilities/skills/${encodeURIComponent(id)}`);
  }

  async writeManagedSkill(
    request: SkillWriteRequest,
  ): Promise<SkillMutationResponse> {
    return this.json("/v1/capabilities/skills", {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  async importManagedSkill(
    request: SkillWriteRequest,
  ): Promise<SkillMutationResponse> {
    return this.json("/v1/capabilities/skills/import", {
      method: "POST",
      body: JSON.stringify({ definition: request }),
    });
  }

  async deleteManagedSkill(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/skills/${encodeURIComponent(id)}?confirm=true`,
      { method: "DELETE" },
    );
  }

  async listMcpConfigurations(): Promise<McpConfiguration[]> {
    return this.json("/v1/capabilities/mcp");
  }

  async getMcpConfiguration(id: string): Promise<McpConfiguration> {
    return this.json(`/v1/capabilities/mcp/${encodeURIComponent(id)}`);
  }

  async upsertMcpConfiguration(
    request: McpConfigurationWriteRequest,
  ): Promise<McpMutationResponse> {
    return this.json("/v1/capabilities/mcp", {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  async reconnectMcpConfiguration(
    id: string,
  ): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/mcp/${encodeURIComponent(id)}/reconnect`,
      { method: "POST" },
    );
  }

  async deleteMcpConfiguration(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/mcp/${encodeURIComponent(id)}?confirm=true`,
      { method: "DELETE" },
    );
  }

  async listWorkspaceContexts(): Promise<WorkspaceContext[]> {
    return this.json("/v1/capabilities/contexts");
  }

  async getWorkspaceContext(id: string): Promise<WorkspaceContext> {
    return this.json(`/v1/capabilities/contexts/${encodeURIComponent(id)}`);
  }

  async upsertWorkspaceContext(
    request: WorkspaceContextWriteRequest,
  ): Promise<WorkspaceContextMutationResponse> {
    return this.json("/v1/capabilities/contexts", {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  async deleteWorkspaceContext(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/contexts/${encodeURIComponent(id)}?confirm=true`,
      { method: "DELETE" },
    );
  }

  async bindSessionContext(
    sessionId: string,
    contextId: string,
  ): Promise<SessionContextView> {
    return this.json(`/v1/sessions/${encodeURIComponent(sessionId)}/context`, {
      method: "POST",
      body: JSON.stringify({ context_id: contextId }),
    });
  }

  async listSchedules(): Promise<ManagedSchedule[]> {
    return this.json("/v1/capabilities/schedules");
  }

  async getSchedule(id: string): Promise<ManagedSchedule> {
    return this.json(
      `/v1/capabilities/schedules/${encodeURIComponent(id)}`,
    );
  }

  async upsertSchedule(
    request: ScheduleWriteRequest,
  ): Promise<ScheduleMutationResponse> {
    return this.json("/v1/capabilities/schedules", {
      method: "POST",
      body: JSON.stringify(request),
    });
  }

  async runScheduleNow(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/schedules/${encodeURIComponent(id)}/run-now`,
      { method: "POST" },
    );
  }

  async enableSchedule(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/schedules/${encodeURIComponent(id)}/enable`,
      { method: "POST" },
    );
  }

  async disableSchedule(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/schedules/${encodeURIComponent(id)}/disable`,
      { method: "POST" },
    );
  }

  async deleteSchedule(id: string): Promise<CapabilityOperationResult> {
    return this.json(
      `/v1/capabilities/schedules/${encodeURIComponent(id)}?confirm=true`,
      { method: "DELETE" },
    );
  }

  async getModelDefault(): Promise<ModelDefault> {
    return this.json("/v1/capabilities/model-default");
  }

  async setModelDefault(modelId: string): Promise<ModelDefaultMutationResponse> {
    return this.json("/v1/capabilities/model-default", {
      method: "POST",
      body: JSON.stringify({ model_id: modelId }),
    });
  }

  async clearModelDefault(): Promise<ModelDefaultMutationResponse> {
    return this.json("/v1/capabilities/model-default", { method: "DELETE" });
  }

  private async json<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await this.fetchFn(`${this.base}${path}`, {
      ...init,
      headers: { ...this.headers, ...(init?.headers ?? {}) },
    });
    if (!res.ok) throw await failed(res);
    return (await res.json()) as T;
  }
}
