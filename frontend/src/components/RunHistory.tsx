import './run-workspace.css';
import type { RunSummary as ApiRunSummary } from '../services/runs.service';

export type RunSummary = ApiRunSummary;

type RunHistoryProps = {
  runs: RunSummary[];
  activeRunId?: string;
  hrefForRun?: (runId: string) => string;
};

const statusLabel: Record<RunSummary['status'], string> = {
  planning: 'In progress',
  searching: 'In progress',
  analysing: 'Summarizing',
  summarizing: 'Summarizing',
  completed: 'Complete',
  failed: 'Needs attention',
  interrupted: 'Interrupted',
  awaiting_answer: 'Needs your answer',
};

export default function RunHistory({ runs, activeRunId, hrefForRun = (id) => `/runs/${encodeURIComponent(id)}` }: RunHistoryProps) {
  return (
    <section className="run-history" aria-labelledby="run-history-title">
      <header className="run-section-heading">
        <div>
          <h2 id="run-history-title">Your runs</h2>
        </div>
      </header>
      {runs.length ? (
        <ul className="run-history-list">
          {runs.map((run) => (
            <li key={run.id}>
              <a className="run-history-link" href={hrefForRun(run.id)} aria-current={run.id === activeRunId ? 'page' : undefined}>
                <span className={`run-status-dot run-status-${run.status}`} aria-hidden="true" />
                <span className="run-history-copy">
                  <span className="run-history-title">{run.title}</span>
                  <span className="run-history-meta">
                    <span>{statusLabel[run.status]}</span><span aria-hidden="true">·</span>
                    <time dateTime={run.createdAt}>{new Date(run.createdAt).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</time>
                  </span>
                </span>
                <svg className="run-chevron" viewBox="0 0 20 20" aria-hidden="true"><path d="m7.5 4.5 5.5 5.5-5.5 5.5" /></svg>
              </a>
            </li>
          ))}
        </ul>
      ) : <p className="run-history-empty">Your saved runs will appear here.</p>}
    </section>
  );
}
