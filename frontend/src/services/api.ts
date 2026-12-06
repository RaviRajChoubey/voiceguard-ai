import type {
  AgentPerformanceItem,
  AuditLogEntry,
  AuditVerification,
  AuthIdentity,
  CallDetail,
  CallSummary,
  ComplianceSummary,
  OverviewMetrics,
  OverviewRange,
  PaginatedResponse,
  PolicyConfigPayload,
  PolicyVersion,
  RoleName,
  SystemPerformance,
  UserAccountSummary,
  ViolationListItem,
} from "../types";

const BASE = "/api/v1";

export interface AuthStatus {
  auth_required: boolean;
  authenticated: boolean;
  token_configured: boolean;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${BASE}${path}`, {
    credentials: "include",
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!resp.ok) {
    const text = await resp.text();
    let msg = `Request failed (${resp.status})`;
    try {
      const parsed = JSON.parse(text);
      if (typeof parsed.detail === "string") {
        msg = parsed.detail;
      } else if (parsed.detail) {
        msg = JSON.stringify(parsed.detail);
      }
    } catch {
      if (text) msg = text;
    }
    throw new ApiError(msg, resp.status);
  }
  return resp.json() as Promise<T>;
}

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") {
      qs.set(k, String(v));
    }
  });
  const str = qs.toString();
  return str ? `?${str}` : "";
}

export const api = {
  health: () => fetch("/health", { credentials: "include" }).then((r) => r.json()),

  getAuthStatus: () => request<AuthStatus>("/auth/status"),

  getAuthMe: () => request<AuthIdentity>("/auth/me"),

  loginSession: (token: string) =>
    request<AuthStatus>("/auth/session", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),

  loginCredentials: (username: string, password: string) =>
    request<AuthIdentity>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),

  logoutSession: () =>
    request<AuthStatus>("/auth/session", {
      method: "DELETE",
    }),

  listUsers: () => request<UserAccountSummary[]>("/users"),

  createUser: (payload: {
    username: string;
    email: string;
    full_name: string;
    role: RoleName;
    password: string;
  }) =>
    request<UserAccountSummary>("/users", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateUserRole: (userId: string, role: RoleName) =>
    request<UserAccountSummary>(`/users/${encodeURIComponent(userId)}/role`, {
      method: "PATCH",
      body: JSON.stringify({ role }),
    }),

  updateUserStatus: (userId: string, is_active: boolean) =>
    request<UserAccountSummary>(`/users/${encodeURIComponent(userId)}/status`, {
      method: "PATCH",
      body: JSON.stringify({ is_active }),
    }),

  issueUserToken: (userId: string, payload: { label?: string; ttl_hours?: number }) =>
    request<{
      session_id: string;
      user_id: string;
      username: string;
      role: RoleName;
      token: string;
      expires_at: string;
    }>(`/users/${encodeURIComponent(userId)}/tokens`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getOverview: (range: OverviewRange = "all") =>
    request<OverviewMetrics>(`/analytics/overview${buildQuery({ range })}`),

  getAgentPerformance: () => request<AgentPerformanceItem[]>("/analytics/agents"),

  listCalls: (params: {
    page?: number;
    page_size?: number;
    search?: string;
    agent_id?: string;
    risk_level?: string;
    processing_status?: string;
    is_safe?: string;
  }) => request<PaginatedResponse<CallSummary>>(`/calls${buildQuery(params)}`),

  getCallDetail: (callId: string) => request<CallDetail>(`/calls/${encodeURIComponent(callId)}`),

  ingestCall: (payload: {
    call_id: string;
    agent_id: string;
    customer_id: string;
    timestamp: string;
    call_duration: number;
    transcript: Array<{ speaker: string; text: string }> | string;
    agent_metadata?: Record<string, unknown>;
  }) =>
    request<{
      call_id: string;
      record_id: string;
      status: string;
      duplicate: boolean;
      message: string;
    }>("/calls", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  uploadCallsFile: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{
      batch_id: string;
      total_submitted: number;
      accepted: number;
      duplicates: number;
      failed: number;
      errors: Array<Record<string, unknown>>;
    }>("/calls/upload", {
      method: "POST",
      body: fd,
    });
  },

  retryCall: (callId: string) =>
    request<CallDetail>(`/calls/${encodeURIComponent(callId)}/retry`, { method: "POST" }),

  listViolations: (params: {
    page?: number;
    page_size?: number;
    severity?: string;
    category?: string;
    review_status?: string;
    agent_id?: string;
    start_date?: string;
    end_date?: string;
    search?: string;
  }) => request<PaginatedResponse<ViolationListItem>>(`/violations${buildQuery(params)}`),

  getReviewQueue: (params?: {
    severity?: string;
    review_status?: string;
    agent_id?: string;
    limit?: number;
  }) =>
    request<CallDetail[]>(
      `/reviews/queue${buildQuery({ limit: 100, ...(params || {}) })}`
    ),

  getReviewHistory: () =>
    request<
      Array<{
        id: string;
        call_record_id: string;
        finding_id: string | null;
        reviewer_id: string;
        reviewer_name: string;
        decision: string;
        comment: string;
        previous_status: string;
        new_status: string;
        created_at: string;
      }>
    >("/reviews/history?limit=50"),

  submitReviewAction: (
    callRecordId: string,
    payload: {
      reviewer_id: string;
      reviewer_name: string;
      decision: "CONFIRMED" | "FALSE_POSITIVE" | "ESCALATED" | "RESOLVED";
      finding_id?: string | null;
      comment: string;
    }
  ) =>
    request(`/reviews/calls/${encodeURIComponent(callRecordId)}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  resolveEscalation: (
    escalationId: string,
    payload: {
      reviewer_id: string;
      reviewer_name: string;
      action: "IN_REVIEW" | "RESOLVED";
      resolution_notes: string;
    }
  ) =>
    request(`/reviews/escalations/${encodeURIComponent(escalationId)}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listPolicies: () => request<PolicyVersion[]>("/policies"),

  createPolicy: (payload: {
    name: string;
    description: string;
    created_by: string;
    rules_config: PolicyConfigPayload;
  }) =>
    request<PolicyVersion>("/policies", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listAuditLogs: (params: {
    page?: number;
    page_size?: number;
    event_type?: string;
    call_id?: string;
    actor?: string;
  }) => request<PaginatedResponse<AuditLogEntry>>(`/audit/logs${buildQuery(params)}`),

  verifyAuditChain: () => request<AuditVerification>("/audit/verify"),

  getSystemPerformance: () => request<SystemPerformance>("/system/performance"),

  getComplianceSummary: (params: {
    start_date?: string;
    end_date?: string;
    agent_id?: string;
    risk_level?: string;
  }) => request<ComplianceSummary>(`/reports/summary${buildQuery(params)}`),

  getReportExportUrl: (params: {
    start_date?: string;
    end_date?: string;
    agent_id?: string;
    risk_level?: string;
  }) => `${BASE}/reports/export${buildQuery(params)}`,
};
