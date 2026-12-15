import { useEffect, useRef, useState, type FormEvent } from 'react';
import type { GeoLocation } from '../lib/geography';
import type { ScoutIntake } from '../services/sse.service';
import { forgetRunPreferences, listRuns, startRun, type RunSummary } from '../services/runs.service';
import { LocationSearch, MarketMap } from './MarketMap';
import RunHistory from './RunHistory';
import CurrencyPicker from './CurrencyPicker';

type ScoutSource = { id: string; label: string; available: boolean; enabled: boolean };
type SearchPreferences = { currency?: string | null; workArrangement?: string | null; sources?: string[] | null; targetPostings?: number | null };
type SearchSettings = { sources: ScoutSource[]; defaultTargetPostings: number; preferences?: SearchPreferences };
const SOURCE_PREFS_KEY = 'talent-market-scout.scout.sources.v2';
const TARGET_PREF_KEY = 'talent-market-scout.scout.targetPostings';

async function loadSearchSettings(): Promise<SearchSettings> {
  const response = await fetch('/api/runs/sources');
  if (!response.ok) throw new Error('Search sources could not be loaded.');
  return response.json();
}

function field(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim() || undefined;
}

function sameSourceSet(left: string[], right: string[]) {
  return left.slice().sort().join('|') === right.slice().sort().join('|');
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
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [defaultTargetPostings, setDefaultTargetPostings] = useState<number>();
  const [targetPostings, setTargetPostings] = useState<number>();
  const [targetDraft, setTargetDraft] = useState<string>();
  const [sources, setSources] = useState<ScoutSource[]>([]);
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [workArrangement, setWorkArrangement] = useState('');
  const [currency, setCurrency] = useState('INR');
  const [rememberPreferences, setRememberPreferences] = useState(false);
  const [hasSavedPreferences, setHasSavedPreferences] = useState(false);
  const [preferencesError, setPreferencesError] = useState('');
  const [forgettingPreferences, setForgettingPreferences] = useState(false);
  const [sourcesLoaded, setSourcesLoaded] = useState(false);
  const [sourcesError, setSourcesError] = useState('');
  const historyToggle = useRef<HTMLButtonElement>(null);
  const historyClose = useRef<HTMLButtonElement>(null);
  const settingsToggle = useRef<HTMLButtonElement>(null);
  const settingsClose = useRef<HTMLButtonElement>(null);
  const editedPreferences = useRef(new Set<string>());
  useEffect(() => {
    setReady(true);
    if (window.location.hash === '#runs') setHistoryOpen(true);
  }, []);

  useEffect(() => {
    let current = true;
    loadSearchSettings().then(({ sources: items, defaultTargetPostings, preferences }) => {
      if (!current) return;
      setDefaultTargetPostings(defaultTargetPostings);
      setSources(items);
      const serverSaved = preferences !== undefined;
      setHasSavedPreferences(serverSaved);
      if (!editedPreferences.current.has('sources')) {
        let stored: string[] | null = null;
        if (!serverSaved) {
          try {
            const value = window.localStorage.getItem(SOURCE_PREFS_KEY);
            if (value) stored = JSON.parse(value) as string[];
          } catch { /* use server defaults when saved preferences are unreadable */ }
        }
        const preferred = serverSaved ? preferences.sources : stored;
        const validPreferred = preferred?.filter((id) => items.some((source) => source.id === id && source.available));
        setSelectedSources(validPreferred?.length ? validPreferred : items.filter((source) => source.available && source.enabled).map((source) => source.id));
      }
      if (!serverSaved) {
        try {
          const savedTarget = Number(window.localStorage.getItem(TARGET_PREF_KEY));
          if (!editedPreferences.current.has('targetPostings') && Number.isSafeInteger(savedTarget) && savedTarget > 0) setTargetPostings(savedTarget);
        } catch { /* use the server default */ }
      }
      if (serverSaved && !editedPreferences.current.has('currency')) setCurrency(preferences.currency || 'INR');
      if (serverSaved && !editedPreferences.current.has('workArrangement')) setWorkArrangement(preferences.workArrangement || '');
      if (serverSaved && !editedPreferences.current.has('targetPostings')) setTargetPostings(preferences.targetPostings ?? undefined);
      setSourcesLoaded(true);
    }).catch((cause: unknown) => {
      if (current) { setSourcesError(cause instanceof Error ? cause.message : 'Search sources could not be loaded.'); setSourcesLoaded(true); }
    });
    return () => { current = false; };
  }, []);

  function changeSources(ids: string[]) {
    editedPreferences.current.add('sources');
    setSelectedSources(ids);
    try { window.localStorage.setItem(SOURCE_PREFS_KEY, JSON.stringify(ids)); } catch { /* preferences still apply for this session */ }
  }

  async function forgetPreferences() {
    setForgettingPreferences(true);
    setPreferencesError('');
    try {
      await forgetRunPreferences();
      setHasSavedPreferences(false);
      setRememberPreferences(false);
      try {
        window.localStorage.removeItem(SOURCE_PREFS_KEY);
        window.localStorage.removeItem(TARGET_PREF_KEY);
      } catch { /* current settings remain available for this session */ }
    } catch (cause) {
      setPreferencesError(cause instanceof Error ? cause.message : 'Saved preferences could not be forgotten. Try again.');
    } finally {
      setForgettingPreferences(false);
    }
  }

  function saveSearchSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (targetDraft !== undefined) {
      const target = targetDraft.trim() ? Number(targetDraft) : defaultTargetPostings;
      if (!Number.isSafeInteger(target) || target < 1) return;
      setTargetPostings(target);
      editedPreferences.current.add('targetPostings');
      try { window.localStorage.setItem(TARGET_PREF_KEY, String(target)); } catch { /* preference still applies for this session */ }
    }
    setSettingsOpen(false);
  }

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
    if (!settingsOpen) return;
    settingsClose.current?.focus();
    const handleKeys = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setSettingsOpen(false); return; }
      if (event.key !== 'Tab') return;
      const focusable = document.querySelectorAll<HTMLElement>('.scout-settings-panel button, .scout-settings-panel input:not(:disabled)');
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    window.addEventListener('keydown', handleKeys);
    return () => { window.removeEventListener('keydown', handleKeys); settingsToggle.current?.focus(); };
  }, [settingsOpen]);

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
    if (forgettingPreferences) return;
    const form = new FormData(event.currentTarget);
    const places = selectedLocations.map(({ id, name, region, country, kind }) => ({ id, name, region, country, kind }));
    const defaultSources = sources.filter((source) => source.available && source.enabled).map((source) => source.id);
    const intake: ScoutIntake = {
      request: field(form, 'request'),
      role: field(form, 'role'),
      ...(places.length ? { places } : { location: locationQuery.trim() || undefined }),
      seniority: field(form, 'seniority'),
      workArrangement: workArrangement || (rememberPreferences || editedPreferences.current.has('workArrangement') ? null : undefined),
      currency,
      targetPostings: targetPostings ?? (rememberPreferences ? defaultTargetPostings : undefined),
      ...(sourcesLoaded && sources.length ? { sources: sameSourceSet(selectedSources, defaultSources) ? null : selectedSources } : {}),
    };

    setError(undefined);
    setActive(true);
    try {
      const created = await startRun(intake, rememberPreferences);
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
        <nav className="scout-quick-actions" aria-label="Scout options">
          <button ref={historyToggle} className="scout-history-toggle" type="button" aria-expanded={historyOpen} aria-haspopup="dialog" aria-controls="scout-history" onClick={() => setHistoryOpen((open) => !open)}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg><span className="visually-hidden">Your runs</span>
          </button>
          <button ref={settingsToggle} className="scout-settings-toggle" type="button" aria-haspopup="dialog" aria-expanded={settingsOpen} onClick={() => { setTargetDraft(undefined); setSettingsOpen(true); }} aria-label="Search settings">
            <svg viewBox="0 0 24 24" aria-hidden="true"><g transform="translate(0 1.3)"><path d="M10.3 2.8h3.4l.5 2.1c.6.2 1.2.5 1.7 1l2-.7 1.7 2.9-1.5 1.6v2l1.5 1.6-1.7 2.9-2-.7c-.5.4-1.1.8-1.7 1l-.5 2.1h-3.4l-.5-2.1a7 7 0 0 1-1.7-1l-2 .7-1.7-2.9L6 11.7v-2L4.4 8.1l1.7-2.9 2 .7c.5-.4 1.1-.8 1.7-1l.5-2.1Z"/><circle cx="12" cy="10.7" r="2.6"/></g></svg>
          </button>
        </nav>
        <div className="scout-intake-content">
          <header className="scout-heading">
            <div className="scout-brand"><img className="scout-app-mark" src="/tent-solid-full.svg" alt="" aria-hidden="true" /><h1 id="intake-heading">Talent Market Scout</h1></div>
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
                <label>Work arrangement<select name="workArrangement" value={workArrangement} onChange={(event) => { editedPreferences.current.add('workArrangement'); setWorkArrangement(event.currentTarget.value); }}>
                  <option value="">Any arrangement</option>
                  <option value="on-site">On-site</option>
                  <option value="hybrid">Hybrid</option>
                  <option value="remote">Remote</option>
                </select></label>
                <CurrencyPicker value={currency} onChange={(value) => { editedPreferences.current.add('currency'); setCurrency(value); }} />
              </fieldset>
            </fieldset>
            <p className="intake-or">or singleton prompt</p>
            <label className="intake-request">Hiring request<textarea name="request" disabled={!ready || active} /></label>
            <label className="remember-preferences"><input type="checkbox" checked={rememberPreferences} disabled={!ready || active} onChange={(event) => setRememberPreferences(event.currentTarget.checked)} />Remember for future runs</label>
            <button type="submit" className="scout-primary intake-request-submit" disabled={!ready || !sourcesLoaded || active || forgettingPreferences}>
              {active && <span className="analysis-loader" aria-hidden="true" />}
              {active ? 'Starting analysis…' : 'Start analysis'}
            </button>
            <span className="visually-hidden" role="status">{active ? 'Starting analysis…' : ''}</span>
            {error && <p className="search-error" role="alert">{error}</p>}
          </form>
          <noscript>Enable JavaScript to start a market search.</noscript>
        </div>
      </section>

      {settingsOpen && <>
        <button className="scout-settings-backdrop" type="button" aria-label="Close search settings" onClick={() => setSettingsOpen(false)} />
        <form className="scout-settings-panel" role="dialog" aria-modal="true" aria-labelledby="scout-settings-title" onSubmit={saveSearchSettings}>
          <button ref={settingsClose} className="scout-settings-close" type="button" onClick={() => setSettingsOpen(false)} aria-label="Close search settings">×</button>
          <h2 id="scout-settings-title">Search settings</h2>
          <label>Target postings
            <input type="number" min={1} step={1} required={targetDraft !== undefined}
              value={targetDraft ?? targetPostings ?? defaultTargetPostings ?? ''}
              onChange={(event) => { editedPreferences.current.add('targetPostings'); setTargetDraft(event.currentTarget.value); }} />
          </label>
          {!sourcesLoaded && <p role="status">Loading sources…</p>}
          {sourcesError && <p className="run-inline-message run-inline-error" role="alert">{sourcesError}</p>}
          <ul className="scout-source-list">{sources.map((source) => <li key={source.id}>
            <label className="scout-source-row">
              <span>{source.label}{!source.available && <small>Unavailable</small>}</span>
              <span className="scout-source-switch">
                <input type="checkbox" role="switch" checked={selectedSources.includes(source.id)}
                  disabled={!source.available || !sourcesLoaded || (selectedSources.includes(source.id) && selectedSources.length === 1)}
                  onChange={(event) => {
                    changeSources(event.currentTarget.checked ? [...selectedSources, source.id] : selectedSources.filter((id) => id !== source.id));
                  }} />
                <span className="scout-source-track" aria-hidden="true" />
              </span>
            </label>
          </li>)}</ul>
          {preferencesError && <p className="run-inline-message run-inline-error" role="alert">{preferencesError}</p>}
          {hasSavedPreferences && <button type="button" className="scout-secondary forget-preferences" disabled={forgettingPreferences} onClick={forgetPreferences}>{forgettingPreferences ? 'Forgetting…' : 'Forget saved preferences'}</button>}
          <button type="submit" className="scout-primary">Done</button>
        </form>
      </>}

      <section className="scout-map" aria-label="Search area">
        <MarketMap selectedLocations={selectedLocations} onSelectionChange={setSelectedLocations} />
      </section>

      {historyOpen && <>
        <button className="scout-history-backdrop" type="button" aria-label="Close run history" onClick={() => setHistoryOpen(false)} />
        <aside className="scout-history-drawer" id="scout-history" role="dialog" aria-modal="true" aria-label="Your runs">
          <button ref={historyClose} className="scout-history-close" type="button" onClick={() => setHistoryOpen(false)} aria-label="Close run history">×</button>
          <RunHistory runs={runs} showEmpty={!runsLoading && !runsError} />
          {runsLoading && <p className="run-loading" role="status">Loading run history…</p>}
          {runsError && <p className="run-inline-message run-inline-error" role="alert">{runsError}</p>}
        </aside>
      </>}

    </main>
  );
}
