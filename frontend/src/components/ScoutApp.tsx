import { useEffect, useState, type FormEvent } from 'react';
import type { GeoLocation } from '../lib/geography';
import type { ScoutIntake } from '../services/sse.service';
import { LocationSearch, MarketMap } from './MarketMap';

function field(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim() || undefined;
}

export default function ScoutApp() {
  const [selectedLocations, setSelectedLocations] = useState<GeoLocation[]>([]);
  const [locationQuery, setLocationQuery] = useState('');
  const [active, setActive] = useState(false);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string>();
  useEffect(() => {
    setReady(true);
  }, []);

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
          <img className="scout-app-mark" src="/tent-solid-full.svg" alt="" aria-hidden="true" />
          <h1 id="intake-heading">Talent Market Scout</h1>
          <a className="scout-runs-link" href="/runs/">Search history</a>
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

    </main>
  );
}
