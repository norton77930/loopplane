// What the settings sections list in the capture (issue #78). Plain records both capture hosts
// answer with, so each section is drawn with a few rows instead of its empty state. The names are
// neutral user data (the product's own words come from the catalogues), the same in every language.

export const SETTINGS_MEMORY = [
  { id: "style", name: "release-notes-style", kind: "user", description: "How release notes are written", snippet: "Short sentences, past tense, one change per line.", status: "available", scope: "owned", actions: ["open", "update", "delete"], problem: null, updated_at: null },
  { id: "terms", name: "team-terms", kind: "shared", description: "Words the team agreed on", snippet: "Conversation, run, folder.", status: "read_only", scope: "shared_read_only", actions: ["open"], problem: null, updated_at: null },
];

export const SETTINGS_SKILLS = [
  { id: "changelog", name: "changelog-writer", description: "Drafts a changelog entry from a diff", source: "managed", status: "available", scope: "owned", actions: ["open", "update", "delete"], problem: null, updated_at: null },
  { id: "reviewer", name: "review-checklist", description: "Walks a change through the team checklist", source: "host", status: "read_only", scope: "shared_read_only", actions: ["open"], problem: null, updated_at: null },
];

export const SETTINGS_MCP = [
  { id: "docs", name: "docs-search", transport: "http", url: "https://mcp.example.invalid", status: "connected", tool_count: 2, tools: ["search", "fetch"], scope: "owned", actions: ["open", "update", "reconnect", "delete"], problem: null, updated_at: null },
  { id: "tracker", name: "issue-tracker", transport: "http", status: "disconnected", tool_count: 0, tools: [], scope: "owned", actions: ["open", "update", "reconnect", "delete"], problem: null, updated_at: null },
];

export const SETTINGS_CONTEXTS = [
  { id: "docs", name: "Docs", description: "Documentation folder", workspace_label: "docs", status: "available", scope: "owned", actions: ["open", "update", "bind", "delete"], problem: null, updated_at: null },
  { id: "notes", name: "Notes", description: "Meeting notes", workspace_label: "notes", status: "available", scope: "owned", actions: ["open", "update", "bind", "delete"], problem: null, updated_at: null },
];

export const SETTINGS_SCHEDULES = [
  { id: "weekly", name: "weekly-summary", description: "Summarise the week", trigger: "Fridays 09:00", instruction: "Summarise this week's changes", enabled: true, status: "enabled", scope: "owned", actions: ["open", "update", "disable", "run_now", "delete"], next_run_at: null, last_run_at: null, problem: null, updated_at: null },
];

export const SETTINGS_MODEL_DEFAULT = {
  model_id: "claude-sonnet-5-5",
  label: "claude-sonnet-5-5",
  status: "available",
  scope: "owned",
  actions: ["set", "clear"],
  problem: null,
  updated_at: null,
};

export const SETTINGS_STATUS = {
  storage_available: true,
  mutations_enabled: true,
  runtime_activation_enabled: true,
  mcp_endpoint_policy_available: true,
  schedule_runner_available: true,
};
