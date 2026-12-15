import type { ScoutIntake, JobPosting, MarketAnalysis } from './sse.service';

export type RunPhase = 'planning' | 'searching' | 'analysing' | 'summarizing' | 'paused' | 'completed' | 'failed' | 'interrupted' | 'awaiting_answer';
export type RunSummary = { id: string; title: string; status: RunPhase; createdAt: string };
export type RunRecord = RunSummary & { description: string | null };
export type RunActivity = { phase: RunPhase; message: string; at: string };

export type RunStreamEvent =
  | { type: 'caught_up'; data: null }
  | { type: 'activity'; data: RunActivity }
  | { type: 'market'; data: { title: string } }
  | { type: 'job'; data: JobPosting & { logo?: string | null } }
  | { type: 'job_excluded'; data: { id: string; reason: string } }
  | { type: 'skill'; data: { key: string; label: string; postingCount: number; jobId: string } }
  | { type: 'skills'; data: { skills: { key: string; label: string; postingCount: number; jobId: string }[] } }
  | { type: 'analysis'; data: MarketAnalysis }
  | { type: 'questions'; data: { questions: string[]; fields?: { id: string; label: string; type: 'text' | 'select'; options: string[] }[] } }
  | { type: 'end'; data: { status: string; message?: string } };

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new Error('Could not reach the scout. Check your connection and try again.');
  }
  if (!response.ok) {
    switch (response.status) {
      case 404: throw new Error('This run could not be found.');
      case 409: throw new Error('This action is no longer available for this run.');
      case 422: throw new Error('Check the information you entered and try again.');
      default: throw new Error('The service could not complete this request. Try again.');
    }
  }
  try { return await response.json() as T; }
  catch { throw new Error('The scout returned an unreadable response. Refresh the page to try again.'); }
}

export function startRun(intake: ScoutIntake, rememberPreferences = false) {
  return requestJson<{ id: string }>('/api/runs', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...intake, rememberPreferences }),
  });
}

export async function forgetRunPreferences() {
  let response: Response;
  try {
    response = await fetch('/api/runs/preferences', { method: 'DELETE' });
  } catch {
    throw new Error('Could not reach the scout. Check your connection and try again.');
  }
  if (!response.ok) throw new Error(response.status === 404
    ? 'Saved preferences could not be found.'
    : 'Saved preferences could not be forgotten. Try again.');
}

export function listRuns() {
  return requestJson<RunSummary[]>('/api/runs');
}

export function getRun(runId: string) {
  return requestJson<RunRecord>(`/api/runs/${encodeURIComponent(runId)}`);
}

export function answerRun(runId: string, answer: string | Record<string, string>) {
  return requestJson<{ id: string }>(`/api/runs/${encodeURIComponent(runId)}/answer`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(typeof answer === 'string' ? { answer } : { answers: answer }),
  });
}

export function stopRun(runId: string, action: 'finish' | 'pause') {
  return requestJson<{ id: string }>(`/api/runs/${encodeURIComponent(runId)}/stop`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action }),
  });
}

export function resumeRun(runId: string) {
  return requestJson<{ id: string }>(`/api/runs/${encodeURIComponent(runId)}/resume`, { method: 'POST' });
}

export function runEventsUrl(runId: string, after?: string) {
  const url = new URL(`/api/runs/${encodeURIComponent(runId)}/events`, window.location.origin);
  if (after) url.searchParams.set('after', after);
  return `${url.pathname}${url.search}`;
}
