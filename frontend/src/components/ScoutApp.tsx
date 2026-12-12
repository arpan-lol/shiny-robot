import { useEffect, useRef, useState, type FormEvent } from 'react';
import type { GeoLocation } from '../lib/geography';
import { streamRun, type JobPosting, type RunRequest, type ScoutIntake } from '../services/sse.service';
import { LocationSearch, MarketMap } from './MarketMap';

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

function PostingRow({ job }: { job: JobPosting }) {
  const [descriptionOpen, setDescriptionOpen] = useState(false);
  const href = postingLink(job.url);
  const salary = [job.salaryMin, job.salaryMax]
    .filter((amount): amount is number => amount != null)
    .map((amount) => amount.toLocaleString());
  const salaryRange = [...new Set(salary)].join('–');

  return (
    <li className="posting-row">
      <article className="posting-card">
        <header className="posting-cover">
          {job.source && <span className="posting-source">{job.source}</span>}
          <h3>{job.title}</h3>
          {(job.company || job.location) && <p className="posting-badges" aria-label="Posting details">
            {job.company && <span className="posting-badge">{job.company}</span>}
            {job.location && <span className="posting-badge">{job.location}</span>}
          </p>}
        </header>
        {salaryRange && job.salaryPredicted === false && (
          <p className="posting-meta">Reported salary {salaryRange} (currency and pay period unspecified)</p>
        )}
        {!!job.cohorts?.length && <p className="posting-meta">Search areas: {job.cohorts.join(', ')}</p>}
        {job.description && (
          <section className="posting-description" aria-label="Posting description">
            <button type="button" className="posting-toggle" aria-expanded={descriptionOpen}
              onClick={() => setDescriptionOpen((open) => !open)}>
              {descriptionOpen ? 'Hide posting details' : 'Read posting details'}
              <span aria-hidden="true">{descriptionOpen ? '−' : '+'}</span>
            </button>
            {descriptionOpen && <p className="posting-excerpt">{job.description}</p>}
          </section>
        )}
        {href && <a className="scout-secondary posting-action" href={href} target="_blank" rel="noreferrer">View original posting <span aria-hidden="true">↗</span></a>}
      </article>
    </li>
  );
}

export default function ScoutApp() {
  const [selectedLocations, setSelectedLocations] = useState<GeoLocation[]>([]);
  const [locationQuery, setLocationQuery] = useState('');
  const [threadId, setThreadId] = useState<string>();
  const [jobs, setJobs] = useState<JobPosting[]>([]);
  const [questions, setQuestions] = useState<string[]>([]);
  const [answer, setAnswer] = useState('');
  const [hasMore, setHasMore] = useState(false);
  const [active, setActive] = useState<Action | null>(null);
  const [ready, setReady] = useState(false);
  const [status, setStatus] = useState('');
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

  async function run(action: Action, request: RunRequest) {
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
    const places = selectedLocations.map(({ id, name, region, country, kind }) => ({ id, name, region, country, kind }));
    const intake: ScoutIntake = {
      request: field(form, 'request'),
      role: field(form, 'role'),
      ...(places.length ? { places } : {
        location: locationQuery.trim() || undefined,
        country: field(form, 'country'),
      }),
      seniority: field(form, 'seniority'),
      workArrangement: field(form, 'workArrangement'),
      currency: field(form, 'currency'),
    };

    void run('start', intake);
  }

  function resume(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reply = answer.trim();
    if (threadId && reply) void run('resume', { threadId, answer: reply });
  }

  return (
    <main className="scout">
      <section className="scout-intake" aria-labelledby="intake-heading">
        <header className="scout-heading">
          <h1 id="intake-heading">Talent Market Scout</h1>
        </header>
        <form onSubmit={start}>
          <fieldset className="intake-fields" disabled={!ready || active !== null}>
            <legend className="visually-hidden">Search criteria</legend>
            <label>Hiring request<textarea name="request" /></label>
            <fieldset className="intake-pair" aria-label="Role details">
              <label>Role<input name="role" /></label>
              <label>Seniority<input name="seniority" /></label>
            </fieldset>
            <LocationSearch
              query={locationQuery}
              onQueryChange={setLocationQuery}
              selectedLocations={selectedLocations}
              onSelectionChange={setSelectedLocations}
              disabled={!ready || active !== null}
            />
            <fieldset className="intake-pair" aria-label="Search preferences">
              <label>Work arrangement<input name="workArrangement" /></label>
              <label>Currency code<input name="currency" /></label>
              <label hidden={selectedLocations.length > 0}>
                Country code<input name="country" disabled={selectedLocations.length > 0} />
              </label>
            </fieldset>
            <button type="submit" className="scout-primary" disabled={!ready || active !== null}>
              {active === 'start' ? 'Searching…' : 'Start search'}
            </button>
          </fieldset>
          <p className="search-status" role="status">{status}</p>
          {error && <p className="search-error" role="alert">{error}</p>}
        </form>
        <noscript>Enable JavaScript to start a market search.</noscript>
      </section>

      <section className="scout-map" aria-label="Search area">
        <MarketMap selectedLocations={selectedLocations} onSelectionChange={setSelectedLocations} />
      </section>

      {questions.length > 0 && (
        <section className="scout-questions" aria-labelledby="questions-heading">
          <h2 id="questions-heading">Clarify your search</h2>
          <ul>{questions.map((question, index) => <li key={`${index}-${question}`}>{question}</li>)}</ul>
          <form onSubmit={resume}>
            <label>Your answer<textarea ref={answerInput} value={answer} onChange={(event) => setAnswer(event.target.value)} disabled={active !== null} /></label>
            <button type="submit" className="scout-primary" disabled={!threadId || !answer.trim() || active !== null}>
              Continue search
            </button>
          </form>
        </section>
      )}

      <section className="scout-results" aria-labelledby="postings-heading">
        <header className="results-heading">
          <h2 id="postings-heading">Live postings</h2>
          {jobs.length > 0 && <span>{jobs.length} {jobs.length === 1 ? 'posting' : 'postings'}</span>}
        </header>
        {jobs.length > 0 && (
          <ul className="posting-list">{jobs.map((job) => <PostingRow key={job.id} job={job} />)}</ul>
        )}
        {hasMore && threadId && (
          <button type="button" className="scout-secondary" disabled={active !== null} onClick={() => void run('more', { threadId, loadMore: true })}>
            {active === 'more' ? 'Loading more…' : 'Load more'}
          </button>
        )}
      </section>

      <section className="scout-findings" aria-labelledby="findings-heading">
        <h2 id="findings-heading">Market findings</h2>
        <p>Market analysis is pending.</p>
      </section>
    </main>
  );
}
