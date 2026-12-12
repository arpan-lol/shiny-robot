import type { JobPosting, MarketAnalysis } from './sse.service';

export type RunPhase = 'planning' | 'searching' | 'analysing' | 'summarizing' | 'completed' | 'failed' | 'interrupted' | 'awaiting_answer';
export type RunSummary = { id: string; title: string; status: RunPhase; createdAt: string };
export type RunRecord = RunSummary & { description: string | null };
export type RunActivity = { phase: RunPhase; message: string; at: string };

export type RunStreamEvent =
  | { type: 'activity'; data: RunActivity }
  | { type: 'market'; data: { title: string } }
  | { type: 'job'; data: JobPosting & { logo?: string | null } }
  | { type: 'analysis'; data: MarketAnalysis }
  | { type: 'questions'; data: { questions: string[] } }
  | { type: 'end'; data: { status: string; hasMore: boolean; message?: string } };

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new Error('Could not reach the scout. Check your connection and try again.');
  }
  if (!response.ok) {
    const message = await response.text().catch(() => '');
    throw new Error(message.trim() || `The scout could not complete this request (HTTP ${response.status}).`);
  }
  try { return await response.json() as T; }
  catch { throw new Error('The scout returned an unreadable response. Refresh the page to try again.'); }
}

export function listRuns() {
  return requestJson<RunSummary[]>('/api/runs');
}

export function getRun(runId: string) {
  return requestJson<RunRecord>(`/api/runs/${encodeURIComponent(runId)}`);
}

export function answerRun(runId: string, answer: string) {
  return requestJson<{ id: string }>(`/api/runs/${encodeURIComponent(runId)}/answer`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ answer }),
  });
}

export function loadMoreRun(runId: string) {
  return requestJson<{ id: string }>(`/api/runs/${encodeURIComponent(runId)}/more`, { method: 'POST' });
}

export function broadenRun(runId: string) {
  return requestJson<{ id: string }>(`/api/runs/${encodeURIComponent(runId)}/broaden`, { method: 'POST' });
}

export function runEventsUrl(runId: string, after?: string) {
  const url = new URL(`/api/runs/${encodeURIComponent(runId)}/events`, window.location.origin);
  if (after) url.searchParams.set('after', after);
  return `${url.pathname}${url.search}`;
}
