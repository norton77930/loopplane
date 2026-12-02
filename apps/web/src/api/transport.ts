import type { ApprovalDecision } from "./client";
import type { RawEvent } from "./types";

export type TransportStatus =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "degraded"
  | "closed";

export interface SubmitOptions {
  model?: string;
  permissionMode?: string;
  uploads?: Array<{ reference: string }>;
}

export interface SessionTransport {
  readonly mode: "rest_sse" | "live";
  openSession(model?: string): Promise<{ session_id: string }>;
  /** `signal` aborts the underlying stream; transports without one may ignore it. */
  streamSession(sessionId: string, signal?: AbortSignal): AsyncGenerator<RawEvent>;
  submit(sessionId: string, prompt: string, options?: SubmitOptions): Promise<unknown>;
  answerApproval(
    sessionId: string,
    requestId: string,
    decision: ApprovalDecision,
  ): Promise<void>;
  answerQuestion(sessionId: string, requestId: string, answers: string[]): Promise<void>;
  cancel(sessionId: string): Promise<void>;
}
