import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import RunDetail, { type RunDetailData, type RunPosting } from './RunDetail';
import { answerRun, getRun, resumeRun, runEventsUrl, stopRun, type RunActivity, type RunStreamEvent } from '../services/runs.service';

function pathRunId() {
  if (typeof window === 'undefined') return '';
  const parts = window.location.pathname.split('/').filter(Boolean);
  return parts[0] === 'runs' ? decodeURIComponent(parts[1] ?? '') : '';
}

function faviconFor(url?: string | null) {
  if (!url) return undefined;
  try {
    const parsed = new URL(url);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') return `${parsed.origin}/favicon.ico`;
  } catch { /* omit an unusable URL */ }
  return undefined;
}

function toPosting(job: RunStreamEvent & { type: 'job' }): RunPosting {
  return {
    id: job.data.id,
    title: job.data.title,
    employer: job.data.company || 'Employer not listed',
    location: job.data.location,
    description: job.data.description || undefined,
    url: job.data.url,
    source: job.data.source,
    publishedAt: job.data.created,
    logoUrl: job.data.logo || faviconFor(job.data.url),
  };
}

function skillIdentity(label: string) {
  return label.trim().toLowerCase().split(/\s+/).join(' ');
}

function mergeSkills(existing: RunDetailData['skills'], incoming: RunDetailData['skills']) {
  const merged = new Map(existing.map((skill) => [skill.key, skill]));
  for (const skill of incoming) {
    // Persisted events redact fields called "key". The skill label is already canonicalized by the backend.
    const key = skillIdentity(skill.label);
    const previous = merged.get(key);
    merged.set(key, previous ? {
      ...previous,
      postingCount: Math.max(previous.postingCount, skill.postingCount),
    } : { ...skill, key });
  }
  return [...merged.values()];
}

function analysisSkills(data: RunStreamEvent['data']): RunDetailData['skills'] {
  const analysis = data as NonNullable<RunDetailData['analysis']>;
  const findings = [...analysis.skills, ...(analysis.recommendations?.topSkills ?? [])];
  return findings.map((item) => ({
    key: skillIdentity(item.label),
    label: item.label,
    postingCount: item.postingCount ?? new Set(item.evidence.map(({ jobId }) => jobId)).size,
    jobId: item.evidence[0]?.jobId ?? `analysis:${item.label}`,
  }));
}

function messageData(event: Event) {
  return JSON.parse((event as MessageEvent<string>).data) as unknown;
}

function StreamErrorPage({ message }: { message: string }) {
  return <main className="run-workspace"><div className="run-load-state" role="alert"><h1>Run unavailable</h1><p>{message}</p><a className="run-back-link" href="/runs/">Return to run history</a></div></main>;
}

export default function RunDetailPage({ runId: suppliedRunId }: { runId?: string }) {
  const runId = suppliedRunId || pathRunId();
  const [run, setRun] = useState<RunDetailData | null>(null);
  const [loadingError, setLoadingError] = useState('');
  const [replaying, setReplaying] = useState(true);
  const lastEventId = useRef('');
  const excludedPostingIdsRef = useRef(new Set<string>());
  const eventSource = useRef<EventSource | null>(null);
  const connectRef = useRef<(after?: string) => void>(() => undefined);

  useEffect(() => {
    if (!runId) {
      setLoadingError('This run link is missing its ID. Open a run from history to continue.');
      return;
    }

    let disposed = false;
    let replayingStream = true;
    let replayUpdates: ((run: RunDetailData) => RunDetailData)[] = [];
    setReplaying(true);
    excludedPostingIdsRef.current = new Set();
    const closeStream = () => {
      eventSource.current?.close();
      eventSource.current = null;
    };
    const update = (change: (current: RunDetailData) => RunDetailData) => {
      if (disposed) return;
      if (replayingStream) replayUpdates.push(change);
      else setRun((current) => current ? change(current) : current);
    };
    const openStream = (after?: string) => {
      if (disposed) return;
      closeStream();
      replayingStream = true;
      setReplaying(true);
      const source = new EventSource(runEventsUrl(runId, after));
      eventSource.current = source;
      source.onopen = () => update((current) => ({ ...current, error: undefined }));
      source.onerror = () => {
        replayingStream = true;
        setReplaying(true);
        setRun((current) => current ? { ...current, error: 'The activity connection was interrupted. The browser will try to reconnect.' } : current);
      };
      source.addEventListener('caught_up', () => {
        if (eventSource.current !== source) return;
        const updates = replayUpdates;
        replayUpdates = [];
        flushSync(() => setRun((current) => current ? updates.reduce((run, change) => change(run), current) : current));
        replayingStream = false;
        setReplaying(false);
      });
      source.addEventListener('stream_end', () => {
        if (eventSource.current === source) closeStream();
      });

      const listen = (name: RunStreamEvent['type'], handler: (data: RunStreamEvent['data'], id: string) => void) => {
        source.addEventListener(name, (raw) => {
          const event = raw as MessageEvent<string>;
          if (event.lastEventId) lastEventId.current = event.lastEventId;
          try { handler(messageData(event) as RunStreamEvent['data'], event.lastEventId); }
          catch { update((current) => ({ ...current, error: 'An activity update could not be read. Refresh the page to reload this run.' })); }
        });
      };

      listen('activity', (data, id) => {
        const activity = data as RunActivity;
        update((current) => ({
          ...current,
          status: activity.phase,
          questions: activity.phase === 'planning' ? undefined : current.questions,
          analysis: activity.phase === 'planning' ? null : current.analysis,
          activities: [...current.activities, { ...activity, id }],
        }));
      });
      listen('market', (data) => update((current) => ({ ...current, title: (data as { title: string }).title })));
      listen('job', (data) => {
        const posting = toPosting({ type: 'job', data: data as Extract<RunStreamEvent, { type: 'job' }>['data'] });
        if (excludedPostingIdsRef.current.has(posting.id)) return;
        update((current) => {
          const exists = current.postings.some(({ id }) => id === posting.id);
          return { ...current, postings: exists ? current.postings.map((item) => item.id === posting.id ? posting : item) : [posting, ...current.postings] };
        });
      });
      listen('job_excluded', (data) => {
        const { id } = data as Extract<RunStreamEvent, { type: 'job_excluded' }>['data'];
        excludedPostingIdsRef.current.add(id);
        update((current) => ({ ...current, postings: current.postings.filter((posting) => posting.id !== id) }));
      });
      listen('skill', (data) => {
        const skill = data as RunDetailData['skills'][number];
        update((current) => ({ ...current, skills: mergeSkills(current.skills, [skill]) }));
      });
      listen('skills', (data) => update((current) => {
        const incoming = (data as { skills: RunDetailData['skills'] }).skills;
        return { ...current, skills: mergeSkills([], incoming) };
      }));
      listen('analysis', (data) => update((current) => ({ ...current, analysis: data as RunDetailData['analysis'], skills: mergeSkills(current.skills, analysisSkills(data)) })));
      listen('questions', (data) => {
        const payload = data as { questions: string[]; fields?: { id: string; label: string; type: 'text' | 'select'; options: string[] }[] };
        update((current) => ({ ...current, status: 'awaiting_answer', questions: Array.isArray(payload) ? { questions: payload } : payload }));
      });
      listen('end', (data) => {
        const end = data as { status: string; message?: string };
        update((current) => ({ ...current, error: end.status === 'analysis_failed'
          ? 'The analysis could not be completed. Try again.'
          : ['failed', 'unavailable'].includes(end.status)
            ? 'The job search could not be completed. Try again.'
            : current.error }));
      });
    };
    connectRef.current = openStream;

    getRun(runId).then((record) => {
      if (disposed) return;
      setRun({ ...record, postings: [], skills: [], activities: [], analysis: null });
      setLoadingError('');
      openStream();
    }).catch((error: unknown) => {
      if (!disposed) setLoadingError(error instanceof Error ? error.message : 'The scout could not load this run.');
    });

    return () => {
      disposed = true;
      closeStream();
    };
  }, [runId]);

  async function submitAnswer(answer: string | Record<string, string>) {
    if (!runId) return;
    setRun((current) => current ? { ...current, error: undefined } : current);
    try {
      await answerRun(runId, answer);
      setRun((current) => current ? { ...current, questions: undefined, status: 'planning', error: undefined } : current);
      connectRef.current(lastEventId.current || undefined);
    } catch (error) {
      setRun((current) => current ? { ...current, error: error instanceof Error ? error.message : 'Your answer could not be sent. Try again.' } : current);
      throw error;
    }
  }

  async function stopCurrentRun(action: 'finish' | 'pause') {
    if (!runId) return;
    await stopRun(runId, action);
  }

  async function resumeCurrentRun() {
    if (!runId) return;
    await resumeRun(runId);
  }

  if (loadingError) return <StreamErrorPage message={loadingError} />;
  if (!run) return <main className="run-workspace"><p className="run-loading" role="status"><span className="analysis-loader" aria-hidden="true" />Loading run…</p></main>;
  return <RunDetail run={run} onAnswer={submitAnswer} onStop={stopCurrentRun} onResume={resumeCurrentRun} replaying={replaying} />;
}
