import { useEffect, useRef, useState, type FormEvent } from 'react';
import type { GeoLocation } from '../lib/geography';
import { streamRun, type JobPosting, type MarketAnalysis, type RunRequest, type ScoutIntake } from '../services/sse.service';
import { LocationSearch, MarketMap } from './MarketMap';

type Action = 'start' | 'resume' | 'more' | 'analyse' | 'rerun';
type SearchSnapshot = { jobs: JobPosting[]; analysis: MarketAnalysis | null };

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

function PostingRow({ job, idPrefix = 'posting-' }: { job: JobPosting; idPrefix?: string }) {
  const [descriptionOpen, setDescriptionOpen] = useState(false);
  const href = postingLink(job.url);
  const salary = [job.salaryMin, job.salaryMax]
    .filter((amount): amount is number => amount != null)
    .map((amount) => amount.toLocaleString());
  const salaryRange = [...new Set(salary)].join('–');

  return (
    <li className="posting-row">
      <article className="posting-card" id={`${idPrefix}${encodeURIComponent(job.id)}`}>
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

function Evidence({ evidence, jobs, anchorPrefix = 'posting-' }: { evidence: { jobId: string; quote: string }[]; jobs: JobPosting[]; anchorPrefix?: string }) {
  return <ul className="evidence-list">{evidence.map((item, index) => {
    const job = jobs.find(({ id }) => id === item.jobId);
    return <li key={`${item.jobId}-${index}`}>
      <blockquote>“{item.quote}”</blockquote>
      {job && <a href={`#${anchorPrefix}${encodeURIComponent(job.id)}`}>{job.title}{job.company ? ` · ${job.company}` : ''}</a>}
    </li>;
  })}</ul>;
}

export default function ScoutApp() {
  const [selectedLocations, setSelectedLocations] = useState<GeoLocation[]>([]);
  const [locationQuery, setLocationQuery] = useState('');
  const [threadId, setThreadId] = useState<string>();
  const [jobs, setJobs] = useState<JobPosting[]>([]);
  const [questions, setQuestions] = useState<string[]>([]);
  const [answer, setAnswer] = useState('');
  const [hasMore, setHasMore] = useState(false);
  const [analysis, setAnalysis] = useState<MarketAnalysis | null>(null);
  const [previousSearches, setPreviousSearches] = useState<SearchSnapshot[]>([]);
  const [expandedPreviousSearches, setExpandedPreviousSearches] = useState<Set<number>>(() => new Set());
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

    if (action === 'analyse') setStatus('Analysing retrieved postings…');
    if (action === 'rerun') setStatus('Searching the broader market…');

    if (action === 'start' || action === 'rerun') {
      setThreadId(undefined);
      setJobs([]);
      setAnalysis(null);
      setQuestions([]);
      setAnswer('');
      setHasMore(false);
      if (action === 'start') setPreviousSearches([]);
    }

    try {
      for await (const event of streamRun(request, controller.signal)) {
        switch (event.name) {
          case 'run':
            setThreadId(event.data.threadId);
            break;
          case 'job': {
            const posting = event.data;
            setAnalysis(null);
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
          case 'analysis':
            setAnalysis(event.data);
            break;
          case 'end': {
            const { status: outcome, hasMore: more, message } = event.data;
            setHasMore(more);
            if (outcome === 'failed' || outcome === 'unavailable' || outcome === 'analysis_failed') {
              setError(message ?? (outcome === 'unavailable'
                ? 'The job source is currently unavailable.'
                : outcome === 'analysis_failed'
                  ? 'The scout could not analyse the retrieved postings.'
                  : 'The scout could not complete the search.'));
              setStatus(outcome === 'analysis_failed' ? 'Analysis could not be completed.' : 'Search interrupted.');
              break;
            }

            setQuestions([]);
            setAnswer('');
            setStatus(message ?? (outcome === 'analysed'
              ? 'Market analysis is ready.'
              : outcome === 'empty'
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

  function analyse() {
    if (threadId && jobs.length && !active) void run('analyse', { threadId, analyse: true });
  }

  function broaden() {
    if (threadId && jobs.length && !active) {
      setPreviousSearches((current) => [...current, { jobs, analysis }]);
      void run('rerun', { threadId, rerun: true });
    }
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
        {previousSearches.map((previous, index) => {
          const expanded = expandedPreviousSearches.has(index);
          return <section className="previous-search" key={`previous-${index}`}>
            <button type="button" className="previous-search-toggle" aria-expanded={expanded}
              aria-controls={`previous-search-${index}`} onClick={() => setExpandedPreviousSearches((current) => {
                const next = new Set(current);
                if (next.has(index)) next.delete(index); else next.add(index);
                return next;
              })}>
              Previous search · {previous.jobs.length} {previous.jobs.length === 1 ? 'posting' : 'postings'}
            </button>
            <section id={`previous-search-${index}`} className="previous-search-content" hidden={!expanded} aria-label={`Previous search ${index + 1}`}>
              <ul className="posting-list">{previous.jobs.map((job) => <PostingRow key={job.id} job={job} idPrefix={`previous-${index}-posting-`} />)}</ul>
              {previous.analysis && <AnalysisPanel analysis={previous.analysis} jobs={previous.jobs} active={active}
                anchorPrefix={`previous-${index}-posting-`} headingId={`previous-findings-${index}`} />}
            </section>
          </section>;
        })}
        {jobs.length > 0 && (
          <ul className="posting-list">{jobs.map((job) => <PostingRow key={job.id} job={job} />)}</ul>
        )}
        {hasMore && threadId && (
          <button type="button" className="scout-secondary" disabled={active !== null} onClick={() => void run('more', { threadId, loadMore: true })}>
            {active === 'more' ? 'Loading more…' : 'Load more'}
          </button>
        )}
        {jobs.length > 0 && threadId && !active && !analysis && (
          <button type="button" className="scout-primary" onClick={analyse}>Analyse retrieved postings</button>
        )}
        {active === 'analyse' && <p className="search-status" role="status">Grounding findings in the retrieved postings…</p>}
        {analysis && <AnalysisPanel analysis={analysis} jobs={jobs} onBroaden={broaden} active={active} />}
      </section>
    </main>
  );
}

function AnalysisPanel({ analysis, jobs, onBroaden, active, anchorPrefix = 'posting-', headingId = 'findings-heading' }: {
  analysis: MarketAnalysis; jobs: JobPosting[]; onBroaden?: () => void; active: Action | null; anchorPrefix?: string; headingId?: string;
}) {
  return <section className="analysis-panel" aria-labelledby={headingId}>
    <h2 id={headingId}>Market brief</h2>
    <p className="analysis-brief">{analysis.brief}</p>
    {!!analysis.skills.length && <section><h3>Skills in demand</h3><ul className="finding-list">{analysis.skills.map((item, i) => <li key={`${item.label}-${i}`}><h4>{item.label}</h4><Evidence evidence={item.evidence} jobs={jobs} anchorPrefix={anchorPrefix} /></li>)}</ul></section>}
    {!!analysis.hiringPatterns.length && <section><h3>Hiring patterns</h3><ul className="finding-list">{analysis.hiringPatterns.map((item, i) => <li key={`${item.label}-${i}`}><h4>{item.label}</h4><Evidence evidence={item.evidence} jobs={jobs} anchorPrefix={anchorPrefix} /></li>)}</ul></section>}
    {analysis.hiringDifficulty && <section><h3>Hiring difficulty</h3><p>{analysis.hiringDifficulty.message}</p></section>}
    <section><h3>Comparable pay</h3>
      {analysis.salary.status === 'insufficient' || !analysis.salary.groups.length
        ? <p>There isn’t enough comparable salary evidence in these postings.</p>
        : <ul className="salary-list">{analysis.salary.groups.map((group, i) => <li key={`${group.currency}-${group.period}-${i}`}>
          <strong>{group.minimum.toLocaleString()}–{group.maximum.toLocaleString()} {group.currency}</strong> <span>per {group.period}; {group.postingCount} postings</span>
          <Evidence evidence={group.evidence} jobs={jobs} anchorPrefix={anchorPrefix} />
        </li>)}</ul>}
    </section>
    {analysis.broaderKeywords && onBroaden && <section className="broader-search" aria-label="Broaden search terms"><p>These results have limited evidence.</p>
      <button type="button" className="scout-secondary" disabled={active !== null} onClick={onBroaden}>{active === 'rerun' ? 'Searching…' : `Search for ${analysis.broaderKeywords}`}</button>
    </section>}
  </section>;
}
