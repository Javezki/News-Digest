import type {
  Dashboard,
  PromptInfo,
  RunRecord,
  RunStart,
  Settings,
  SourceRow,
  Summary,
} from './types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: init?.body ? { 'Content-Type': 'application/json' } : undefined,
    ...init,
  });
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    try {
      const body = await resp.json();
      if (body.detail) detail = String(body.detail);
    } catch {
      /* keep generic message */
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  dashboard: () => request<Dashboard>('/api/dashboard'),
  getPrompt: (id: number) => request<PromptInfo>(`/api/prompts/${id}`),
  createPrompt: (topic: string, run_time: string, enabled: boolean) =>
    request<PromptInfo>('/api/prompts', {
      method: 'POST',
      body: JSON.stringify({ topic, run_time, enabled }),
    }),
  updatePrompt: (id: number, topic: string, run_time: string, enabled: boolean) =>
    request<PromptInfo>(`/api/prompts/${id}/update`, {
      method: 'POST',
      body: JSON.stringify({ topic, run_time, enabled }),
    }),
  deletePrompt: (id: number) =>
    request<{ deleted: number }>(`/api/prompts/${id}/delete`, { method: 'POST' }),
  togglePrompt: (id: number) =>
    request<{ id: number; enabled: boolean }>(`/api/prompts/${id}/toggle`, { method: 'POST' }),
  startRun: (id: number) =>
    request<RunStart>(`/api/prompts/${id}/run`, { method: 'POST' }),
  getRun: (runId: string) => request<RunRecord>(`/api/runs/${runId}`),
  summary: (id: number) => request<Summary>(`/api/summaries/${id}`),
  sources: () => request<SourceRow[]>('/api/sources'),
  setExcluded: (domain: string, excluded: boolean) =>
    request<{ domain: string; excluded: boolean }>(
      `/api/sources/${encodeURIComponent(domain)}/exclude`,
      { method: 'POST', body: JSON.stringify({ excluded }) },
    ),
  assess: (domain: string) =>
    request<{ domain: string; bias: { bias?: string; media_bias_factuality_rating?: string; notes?: string } }>(
      `/api/sources/${encodeURIComponent(domain)}/assess`,
      { method: 'POST' },
    ),
  getSettings: () => request<Settings>('/api/settings'),
  saveSettings: (payload: Partial<Settings>) =>
    request<Settings>('/api/settings', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};