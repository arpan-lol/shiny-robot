import { useEffect, useRef, useState, type FormEvent } from 'react';
import type { GeoLocation } from '../lib/geography';
import type { ScoutIntake } from '../services/sse.service';
import { listRuns, type RunSummary } from '../services/runs.service';
import { LocationSearch, MarketMap } from './MarketMap';
import RunHistory from './RunHistory';

function field(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim() || undefined;
}

export default function ScoutApp() {
  const [selectedLocations, setSelectedLocations] = useState<GeoLocation[]>([]);
  const [locationQuery, setLocationQuery] = useState('');
  const [active, setActive] = useState(false);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string>();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsError, setRunsError] = useState('');
  const historyToggle = useRef<HTMLButtonElement>(null);
  const historyClose = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    setReady(true);
    if (window.location.hash === '#runs') setHistoryOpen(true);
  }, []);

  useEffect(() => {
    if (!historyOpen) return;
    let active = true;
    setRunsLoading(true);
    setRunsError('');
    listRuns().then((items) => { if (active) setRuns(items); })
      .catch((cause: unknown) => { if (active) setRunsError(cause instanceof Error ? cause.message : 'Run history could not be loaded. Refresh to try again.'); })
      .finally(() => { if (active) setRunsLoading(false); });
    return () => { active = false; };
  }, [historyOpen]);

  useEffect(() => {
    if (!historyOpen) return;
    historyClose.current?.focus();
    const handleKeys = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setHistoryOpen(false); return; }
      if (event.key !== 'Tab') return;
      const focusable = document.querySelectorAll<HTMLElement>('#scout-history button, #scout-history a[href]');
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    window.addEventListener('keydown', handleKeys);
    return () => { window.removeEventListener('keydown', handleKeys); historyToggle.current?.focus(); };
  }, [historyOpen]);

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const places = selectedLocations.map(({ id, name, region, country, kind }) => ({ id, name, region, country, kind }));
    const intake: ScoutIntake = {
      request: field(form, 'request'),
      role: field(form, 'role'),
      ...(places.length ? { places } : { location: locationQuery.trim() || undefined }),
      seniority: field(form, 'seniority'),
      workArrangement: field(form, 'workArrangement'),
      currency: field(form, 'currency'),
    };

    setError(undefined);
    setActive(true);
    try {
      const response = await fetch('/api/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(intake),
      });
      if (!response.ok) throw new Error(`The scout could not create this search (HTTP ${response.status}).`);
      const created = await response.json() as { id?: unknown };
      if (typeof created.id !== 'string' || !created.id) throw new Error('The scout did not receive a search ID.');
      window.location.assign(`/runs/${encodeURIComponent(created.id)}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The scout could not create this search.');
      setActive(false);
    }
  }

  return (
    <main className="scout">
      <section className="scout-intake" aria-labelledby="intake-heading">
        <header className="scout-heading">
          <div className="scout-brand"><img className="scout-app-mark" src="/tent-solid-full.svg" alt="" aria-hidden="true" /><h1 id="intake-heading">Talent Market Scout</h1></div>
          <button ref={historyToggle} className="scout-history-toggle" type="button" aria-expanded={historyOpen} aria-haspopup="dialog" aria-controls="scout-history" onClick={() => setHistoryOpen((open) => !open)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg><span>Your runs</span>
          </button>
        </header>
        <form onSubmit={start} aria-busy={active}>
          <fieldset className="intake-fields" disabled={!ready || active}>
            <legend className="visually-hidden">Search criteria</legend>
            <fieldset className="intake-pair" aria-label="Role details">
              <label>Role<input name="role" /></label>
              <label>Seniority<input name="seniority" /></label>
            </fieldset>
            <LocationSearch
              query={locationQuery}
              onQueryChange={setLocationQuery}
              selectedLocations={selectedLocations}
              onSelectionChange={setSelectedLocations}
              disabled={!ready || active}
            />
            <fieldset className="intake-pair" aria-label="Search preferences">
              <label>Work arrangement<select name="workArrangement" defaultValue="">
                <option value="">Any arrangement</option>
                <option value="on-site">On-site</option>
                <option value="hybrid">Hybrid</option>
                <option value="remote">Remote</option>
              </select></label>
              <label>Currency<input name="currency" defaultValue="INR" /></label>
            </fieldset>
          </fieldset>
          <p className="intake-or">or singleton prompt</p>
          <label className="intake-request">Hiring request<textarea name="request" disabled={!ready || active} /></label>
          <button type="submit" className="scout-primary intake-request-submit" disabled={!ready || active}>
            {active && <span className="analysis-loader" aria-hidden="true" />}
            {active ? 'Starting analysis…' : 'Start analysis'}
          </button>
          <span className="visually-hidden" role="status">{active ? 'Starting analysis…' : ''}</span>
          {error && <p className="search-error" role="alert">{error}</p>}
        </form>
        <noscript>Enable JavaScript to start a market search.</noscript>
      </section>

      <section className="scout-map" aria-label="Search area">
        <MarketMap selectedLocations={selectedLocations} onSelectionChange={setSelectedLocations} />
      </section>

      {historyOpen && <>
        <button className="scout-history-backdrop" type="button" aria-label="Close run history" onClick={() => setHistoryOpen(false)} />
        <aside className="scout-history-drawer" id="scout-history" role="dialog" aria-modal="true" aria-label="Your runs">
          <button ref={historyClose} className="scout-history-close" type="button" onClick={() => setHistoryOpen(false)} aria-label="Close run history">×</button>
          <RunHistory runs={runs} />
          {runsLoading && <p className="run-loading" role="status">Loading run history…</p>}
          {runsError && <p className="run-inline-message run-inline-error" role="alert">{runsError}</p>}
        </aside>
      </>}

    </main>
  );
}
