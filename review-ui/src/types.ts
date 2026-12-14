export type CaseStatus = "active" | "needs_input" | "complete" | "exhausted" | "archived";

export interface Organization {
  id: string;
  name: string;
  slug: string;
  role: string;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
}

export interface ResearchCase {
  id: string;
  organization_id: string;
  code: string;
  title: string;
  client_name: string | null;
  goal: string;
  status: CaseStatus;
  stage: string;
  next_action: string | null;
  due_date: string | null;
  created_at: string;
  updated_at: string;
  coverage?: number;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface CaseCreatePayload {
  code: string;
  title: string;
  client_name?: string;
  goal: string;
  due_date?: string;
}
