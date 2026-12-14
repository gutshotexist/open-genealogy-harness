import type {
  CaseCreatePayload,
  LoginPayload,
  Organization,
  ResearchCase,
  User,
} from "./types";

const TOKEN_KEY = "genealogy.access_token";
const ORGANIZATION_KEY = "genealogy.organization_id";

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const token = localStorage.getItem(TOKEN_KEY);
  const organizationId = localStorage.getItem(ORGANIZATION_KEY);
  const response = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(organizationId ? { "X-Organization-ID": organizationId } : {}),
      ...(options?.headers || {}),
    },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || payload.error || `HTTP ${response.status}`);
  }
  return payload as T;
}

export const authStore = {
  token: () => localStorage.getItem(TOKEN_KEY),
  organizationId: () => localStorage.getItem(ORGANIZATION_KEY),
  setToken: (token: string) => localStorage.setItem(TOKEN_KEY, token),
  setOrganization: (id: string) => localStorage.setItem(ORGANIZATION_KEY, id),
  clear: () => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(ORGANIZATION_KEY);
  },
};

export const api = {
  login: (payload: LoginPayload) =>
    request<{ access_token: string; token_type: "bearer" }>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  me: () => request<User>("/api/v1/me"),
  organizations: () => request<Organization[]>("/api/v1/organizations"),
  cases: () => request<ResearchCase[]>("/api/v1/cases"),
  createCase: (payload: CaseCreatePayload) =>
    request<ResearchCase>("/api/v1/cases", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
