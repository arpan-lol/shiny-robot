import { useEffect, useState } from 'react';
import RunHistory from './RunHistory';
import { listRuns, type RunSummary } from '../services/runs.service';

export default function RunHistoryPage() {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    listRuns().then((items) => {
      if (active) setRuns(items);
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof Error ? cause.message : 'Run history could not be loaded. Refresh to try again.');
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  return <main className="run-workspace">
    <header className="run-history-topline"><a className="run-back-link" href="/">Talent Market Scout</a></header>
    <RunHistory runs={runs} showEmpty={!loading && !error} />
    {loading && <p className="run-loading" role="status">Loading run history…</p>}
    {error && <p className="run-inline-message run-inline-error" role="alert">{error}</p>}
  </main>;
}
