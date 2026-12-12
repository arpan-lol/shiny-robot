import { useEffect, useRef, useState, type FormEvent } from 'react';
import { DEFAULT_RADIUS_KM, findNearbyCities, isValidRadius, type City } from '../lib/geography';
import { streamRun, type JobPosting, type RunRequest, type ScoutIntake } from '../services/sse.service';
import { CitySearch, MarketMap, RadiusControl } from './MarketMap';

type Action = 'start' | 'resume' | 'more';

function field(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim() || undefined;
}

function postingLink(url?: string | null) {
  if (!url) return undefined;

  try {
    const link = new URL(url);
    if (link.protocol === 'https:' || link.protocol === 'http:') return link.href;
  } catch {
    return undefined;
  }
}

function PostingCard({ job }: { job: JobPosting }) {
  const href = postingLink(job.url);
  const meta = [job.company, job.location].filter(Boolean).join(' · ');
  const salary = [job.salaryMin, job.salaryMax]
    .filter((amount): amount is number => amount != null)
    .map((amount) => amount.toLocaleString());
  const salaryRange = [...new Set(salary)].join('–');

  return (
    <li className="posting-card">
      <article>
        <header className="posting-cover">
          <div>
            <h3>{href ? <a href={href}>{job.title}</a> : job.title}</h3>
            {meta && <p className="posting-meta">{meta}</p>}
          </div>
          <a className="posting-attribution" href="https://www.adzuna.co.uk/">Adzuna</a>
        </header>
        {salaryRange && job.salaryPredicted === false && (
          <p className="posting-meta">Reported salary {salaryRange} (currency and pay period unspecified)</p>
        )}
        {!!job.cohorts?.length && <p className="posting-meta">Search areas: {job.cohorts.join(', ')}</p>}
        {job.description && (
          <details className="posting-details">
            <summary>Read posting excerpt</summary>
            <p>{job.description}</p>
          </details>
        )}
      </article>
    </li>
  );
}

export default function ScoutApp() {
  const [city, setCity] = useState<City | null>(null);
  const [location, setLocation] = useState('');
  const [radiusKm, setRadiusKm] = useState(DEFAULT_RADIUS_KM);
  const [threadId, setThreadId] = useState<string>();
  const [jobs, setJobs] = useState<JobPosting[]>([]);
  const [questions, setQuestions] = useState<string[]>([]);
  const [answer, setAnswer] = useState('');
  const [hasMore, setHasMore] = useState(false);
  const [active, setActive] = useState<Action | null>(null);
  const [ready, setReady] = useState(false);
  const [status, setStatus] = useState('Start a search to see live Adzuna postings.');
  const [error, setError] = useState<string>();
  const stream = useRef<AbortController | null>(null);
  const answerInput = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    setReady(true);
    return () => stream.current?.abort();
  }, []);

  useEffect(() => {
    if (questions.length && !active) answerInput.current?.focus();
  }, [questions, active]);

  async function run(action: Action, getRequest: () => RunRequest | Promise<RunRequest>) {
    if (stream.current) return;

    const controller = new AbortController();
    stream.current = controller;
    setActive(action);
    setError(undefined);
    setStatus(action === 'more' ? 'Loading more postings…' : 'Searching for live postings…');

    if (action === 'start') {
      setThreadId(undefined);
      setJobs([]);
      setQuestions([]);
      setAnswer('');
      setHasMore(false);
    }

    try {
      const request = await getRequest();
      for await (const event of streamRun(request, controller.signal)) {
        switch (event.name) {
          case 'run':
            setThreadId(event.data.threadId);
            break;
          case 'job': {
            const posting = event.data;
            setQuestions([]);
            setJobs((current) => {
              const existing = current.find((job) => job.id === posting.id);
              if (!existing) return [posting, ...current];
              const cohorts = [...new Set([...(existing.cohorts ?? []), ...(posting.cohorts ?? [])])];
              return current.map((job) => job.id === posting.id ? { ...job, ...posting, cohorts } : job);
            });
            break;
          }
          case 'questions':
            setQuestions(event.data.questions);
            setAnswer('');
            setStatus('The scout needs more detail to continue.');
            break;
          case 'end': {
            const { status: outcome, hasMore: more, message } = event.data;
            setHasMore(more);
            if (outcome === 'failed' || outcome === 'unavailable') {
              setError(message ?? (outcome === 'unavailable'
                ? 'The job source is currently unavailable.'
                : 'The scout could not complete the search.'));
              setStatus('Search interrupted.');
              break;
            }

            setQuestions([]);
            setAnswer('');
            setStatus(message ?? (outcome === 'empty'
              ? action === 'more' ? 'No additional postings were found.' : 'No postings matched this search.'
              : 'Job postings retrieved.'));
            break;
          }
        }
      }
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'The scout could not complete the search.');
        setStatus('Search interrupted.');
      }
    } finally {
      stream.current = null;
      if (!controller.signal.aborted) setActive(null);
    }
  }

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const searchArea = city
      ? [city.name, city.region === city.name ? '' : city.region].filter(Boolean).join(', ')
      : location.trim();
    const intake: ScoutIntake = {
      request: field(form, 'request'),
      role: field(form, 'role'),
      location: searchArea || undefined,
      country: city?.country ?? field(form, 'country'),
      seniority: field(form, 'seniority'),
      workArrangement: field(form, 'workArrangement'),
      currency: field(form, 'currency'),
    };

    if (city && !isValidRadius(radiusKm)) {
      setError('Enter a positive whole number for the search radius.');
      return;
    }

    void run('start', async () => {
      if (!city) return intake;

      const nearbyCities = await findNearbyCities(city, radiusKm);
      return { ...intake, radiusKm, latitude: city.latitude, longitude: city.longitude, nearbyCities };
    });
  }

  function resume(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reply = answer.trim();
    if (threadId && reply) void run('resume', () => ({ threadId, answer: reply }));
  }

  return (
    <main className="scout-shell">
      <header className="scout-header">
        <h1>Talent Market Scout</h1>
      </header>

      <div className="scout-workspace">
        <section className="scout-panel intake-panel" aria-labelledby="intake-heading">
          <h2 id="intake-heading">Search the market</h2>
          <form onSubmit={start}>
            <fieldset disabled={!ready || active !== null}>
              <legend>Share what you know. All fields are optional.</legend>
              <label>Hiring request<textarea name="request" /></label>
              <label>Role<input name="role" /></label>
              <CitySearch location={location} onLocationChange={setLocation} city={city} onCityChange={setCity} />
              <RadiusControl radiusKm={radiusKm} onRadiusChange={setRadiusKm} disabled={!city} />
              {!city && <p className="intake-hint">Select a city from the map index to set a search radius.</p>}
              <details>
                <summary>More search details</summary>
                <div className="search-details">
                  <label hidden={city !== null}>Country code<input name="country" disabled={city !== null} /></label>
                  <label>Seniority<input name="seniority" /></label>
                  <label>Work arrangement<input name="workArrangement" /></label>
                  <label>Currency code<input name="currency" /></label>
                </div>
              </details>
              <button type="submit" className="primary">Start search</button>
            </fieldset>
          </form>
          <noscript>Enable JavaScript to start a market search.</noscript>
        </section>

        <section className="scout-panel map-panel" aria-label="Search area">
          <MarketMap city={city} radiusKm={radiusKm} />
        </section>
      </div>

      {questions.length > 0 && (
        <section className="scout-panel questions-panel" aria-labelledby="questions-heading">
          <h2 id="questions-heading">Clarify your search</h2>
          <ul>{questions.map((question, index) => <li key={`${index}-${question}`}>{question}</li>)}</ul>
          <form onSubmit={resume}>
            <label>Your answer<textarea ref={answerInput} value={answer} onChange={(event) => setAnswer(event.target.value)} disabled={active !== null} /></label>
            <button type="submit" className="primary" disabled={!threadId || !answer.trim() || active !== null}>
              Continue search
            </button>
          </form>
        </section>
      )}

      <section className="scout-panel results-panel" aria-labelledby="postings-heading">
        <div className="results-heading">
          <h2 id="postings-heading">Live postings</h2>
          {jobs.length > 0 && <span>{jobs.length} {jobs.length === 1 ? 'posting' : 'postings'}</span>}
        </div>
        <p className="search-status" role="status">{status}</p>
        {error && <p className="search-error" role="alert">{error}</p>}
        {jobs.length > 0 && (
          <ul className="posting-list">{jobs.map((job) => <PostingCard key={job.id} job={job} />)}</ul>
        )}
        {hasMore && threadId && (
          <button type="button" disabled={active !== null} onClick={() => void run('more', () => ({ threadId, loadMore: true }))}>
            {active === 'more' ? 'Loading more…' : 'Load more'}
          </button>
        )}
      </section>

      <section className="scout-panel findings-panel" aria-labelledby="findings-heading">
        <h2 id="findings-heading">Market findings</h2>
        <p>Market analysis is pending.</p>
      </section>
    </main>
  );
}
