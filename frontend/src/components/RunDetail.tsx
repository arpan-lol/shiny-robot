import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { MarketAnalysis } from '../services/sse.service';
import './run-workspace.css';

export type RunPosting = {
  id: string;
  title: string;
  employer: string;
  logoUrl?: string | null;
  location?: string | null;
  description?: string;
  url?: string | null;
  source?: string | null;
  publishedAt?: string | null;
};

export type RunActivity = {
  id: string;
  phase: 'planning' | 'searching' | 'analysing' | 'summarizing' | 'completed' | 'failed' | 'interrupted' | 'awaiting_answer';
  message: string;
  at: string;
};
export type RunSkill = { key: string; label: string; postingCount: number; jobId: string };
export type ClarificationField = { id: string; label: string; type: 'text' | 'select'; options: string[] };
export type Clarification = { questions: string[]; fields?: ClarificationField[] };

export type RunDetailData = {
  id: string;
  title: string;
  description: string | null;
  createdAt: string;
  status: RunActivity['phase'];
  postings: RunPosting[];
  skills: RunSkill[];
  activities: RunActivity[];
  analysis?: MarketAnalysis | null;
  questions?: Clarification;
  error?: string;
  hasMore?: boolean;
  broaderKeywords?: string;
};

function initials(name: string) {
  return name.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
}

function safeHref(raw?: string | null) {
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : undefined;
  } catch { return undefined; }
}

function EmployerMark({ posting }: { posting: RunPosting }) {
  const [failed, setFailed] = useState(false);
  return <span className="employer-mark" aria-hidden="true">
    {posting.logoUrl && !failed ? <img src={posting.logoUrl} alt="" onError={() => setFailed(true)} /> : initials(posting.employer)}
  </span>;
}

function SkillBadge({ skill, logoUrl }: { skill: RunSkill; logoUrl?: string | null }) {
  const [failed, setFailed] = useState(false);
  return <li className="skill-badge" key={skill.key}>
    {logoUrl && !failed ? <img src={logoUrl} alt="" aria-hidden="true" onError={() => setFailed(true)} /> : <span className="skill-badge-fallback" aria-hidden="true">{initials(skill.label)}</span>}
    {skill.postingCount > 1 && <strong>{skill.postingCount}</strong>}
    <span>{skill.label}</span>
  </li>;
}

type PostingHighlights = { quotes: Map<string, Set<string>>; skills: RegExp | null };
type HighlightRange = { start: number; end: number };

function PostingDialog({ postings, selectedId, grid, highlights, onReadMore, onClose }: { postings: RunPosting[]; selectedId: string | null; grid: boolean; highlights: PostingHighlights; onReadMore: (id: string) => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());

  useLayoutEffect(() => {
    if ((selectedId || grid) && dialog.current) {
      const wasClosed = !dialog.current.open;
      if (wasClosed) dialog.current.showModal();
      const selected = selectedId ? dialog.current.querySelector<HTMLElement>(`#source-${CSS.escape(selectedId)}`) : null;
      selected?.scrollIntoView({ block: 'nearest' });
      selected?.focus({ preventScroll: true });
      if (wasClosed && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        const duration = Number.parseFloat(getComputedStyle(dialog.current).getPropertyValue('--queue-motion-ms'));
        dialog.current.animate([{ opacity: 0, scale: '.985' }, { opacity: 1, scale: '1' }], { duration, easing: 'ease-out' });
      }
    }
    else if (dialog.current?.open) dialog.current.close();
  }, [selectedId, grid]);

  useEffect(() => () => { if (dialog.current?.open) dialog.current.close(); }, []);

  useEffect(() => setExpandedIds(new Set()), [selectedId]);

  return <dialog ref={dialog} className={`posting-dialog${grid ? ' is-grid' : ' is-single'}`} aria-labelledby="posting-dialog-title" onClose={onClose} onClick={(event) => {
    if (event.target === dialog.current) dialog.current?.close();
  }}>
    <header className="posting-dialog-header">
      <h2 id="posting-dialog-title">{grid ? 'Matching roles' : postings.find((posting) => posting.id === selectedId)?.title ?? 'Job posting'}</h2>
      <button className="icon-button" type="button" aria-label="Close posting" onClick={() => dialog.current?.close()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" /></svg>
      </button>
    </header>
    <div className="posting-dialog-body">
      <div className="posting-dialog-grid">{postings.filter((posting) => grid || posting.id === selectedId).map((posting) => {
        const href = safeHref(posting.url);
        const expanded = expandedIds.has(posting.id);
        return <article className="posting-dialog-card" key={posting.id} id={`source-${posting.id}`} tabIndex={-1}>
          <header className="posting-dialog-card-head"><EmployerMark posting={posting} /><div><h3>{renderHighlights(posting.title, highlightRanges(posting.title, posting.id, highlights))}</h3><p>{[posting.employer, posting.location].filter(Boolean).join(' · ')}</p></div></header>
          {posting.description && <div className="posting-dialog-card-copy"><p className={expanded ? '' : 'is-clamped'}>{renderHighlights(posting.description, highlightRanges(posting.description, posting.id, highlights))}</p>
            <button type="button" className="text-action" aria-expanded={grid ? undefined : expanded} onClick={() => grid ? onReadMore(posting.id) : setExpandedIds((ids) => { const next = new Set(ids); if (next.has(posting.id)) next.delete(posting.id); else next.add(posting.id); return next; })}>{grid ? 'Read more' : expanded ? 'Read less' : 'Read more'}</button>
          </div>}
          <footer className="posting-dialog-card-foot"><span>{posting.source ?? posting.employer}{posting.publishedAt ? ` · ${new Date(posting.publishedAt).toLocaleDateString(undefined, { dateStyle: 'medium' })}` : ''}</span>{href && <a className="view-posting" href={href} target="_blank" rel="noreferrer">View <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 4h9v9M16 4 8 12M14 11v5H4V6h5" /></svg></a>}</footer>
        </article>;
      })}</div>
    </div>
  </dialog>;
}

function postingHighlights(analysis?: MarketAnalysis | null): PostingHighlights {
  const quotes = new Map<string, Set<string>>();
  if (!analysis) return { quotes, skills: null };

  const sources = [
    ...analysis.hiringPatterns,
    ...analysis.salary.groups,
    ...(analysis.recommendations?.titles ?? []),
    ...(analysis.recommendations?.payBands ?? []),
  ];
  for (const source of sources) {
    for (const { jobId, quote } of source.evidence) {
      if (!quote.trim()) continue;
      if (!quotes.has(jobId)) quotes.set(jobId, new Set());
      quotes.get(jobId)?.add(quote);
    }
  }

  const labels = new Set([...analysis.skills, ...(analysis.recommendations?.topSkills ?? [])]
    .map(({ label }) => label.trim()).filter(Boolean));
  const terms = [...labels].sort((left, right) => right.length - left.length)
    .map((label) => label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const skills = terms.length
    ? new RegExp(`(?<![\\p{L}\\p{N}_])(?:${terms.join('|')})(?![\\p{L}\\p{N}_])`, 'giu')
    : null;
  return { quotes, skills };
}

function highlightRanges(text: string, jobId: string, highlights: PostingHighlights): HighlightRange[] {
  const ranges: HighlightRange[] = [];
  for (const quote of highlights.quotes.get(jobId) ?? []) {
    for (let start = text.indexOf(quote); start >= 0; start = text.indexOf(quote, start + quote.length)) {
      ranges.push({ start, end: start + quote.length });
    }
  }
  if (highlights.skills) {
    for (const match of text.matchAll(highlights.skills)) {
      ranges.push({ start: match.index, end: match.index + match[0].length });
    }
  }
  const merged: HighlightRange[] = [];
  for (const range of ranges.sort((left, right) => left.start - right.start)) {
    const last = merged.at(-1);
    if (last && range.start < last.end) last.end = Math.max(last.end, range.end);
    else merged.push(range);
  }
  return merged;
}

function renderHighlights(text: string, ranges: HighlightRange[]) {
  if (!ranges.length) return text;
  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  for (const span of ranges) {
    if (span.start > cursor) nodes.push(text.slice(cursor, span.start));
    nodes.push(<mark className="posting-evidence-mark" key={span.start}>{text.slice(span.start, span.end)}</mark>);
    cursor = span.end;
  }
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

function PostingPreview({ posting, highlights }: { posting: RunPosting; highlights: PostingHighlights }) {
  if (!posting.description) return null;
  const firstMatch = highlightRanges(posting.description, posting.id, highlights)[0];
  if (!firstMatch) return null;
  const end = posting.description.indexOf('\n', firstMatch.end);
  const text = posting.description.slice(firstMatch.start, end === -1 ? undefined : end);
  return <span className="posting-card-preview">{renderHighlights(text, highlightRanges(text, posting.id, highlights))}</span>;
}

function SourceCitation({ posting, onOpen }: { posting: RunPosting; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  return <button className="source-citation" type="button" title={posting.source ?? posting.employer} onClick={onOpen} aria-haspopup="dialog" aria-label={`Open source posting: ${posting.title} at ${posting.employer}`}>
    {posting.logoUrl && !failed ? <img src={posting.logoUrl} alt="" onError={() => setFailed(true)} /> : <span className="source-citation-fallback" aria-hidden="true">{initials(posting.source ?? posting.employer)}</span>}
    <span>{posting.source ?? posting.employer}</span>
  </button>;
}

function EvidenceList({ evidence, postings, openPosting }: { evidence: { jobId: string; quote: string }[]; postings: RunPosting[]; openPosting: (id: string) => void }) {
  const sources = new Set(evidence.map(({ jobId }) => jobId));
  const matched = postings.filter(({ id }) => sources.has(id));
  if (!matched.length) return null;
  return <ul className="report-evidence">{matched.map((posting) =>
    <li key={posting.id}><SourceCitation posting={posting} onOpen={() => openPosting(posting.id)} /></li>
  )}</ul>;
}

function PayDistribution({ group, postings, openPosting }: { group: MarketAnalysis['salary']['groups'][number]; postings: RunPosting[]; openPosting: (id: string) => void }) {
  const distributions = [
    ['Lower-bound pay', group.lowerBoundDistribution],
    ['Upper-bound pay', group.upperBoundDistribution],
  ] as const;
  return <div className="pay-distributions">{distributions.map(([label, distribution]) => distribution && <div className="pay-distribution" key={label}>
    <h5>{label}</h5>
    <p>Median {group.currency} {distribution.median.toLocaleString()} / {group.period}</p>
    <p className="report-count">Middle 50%: {group.currency} {distribution.q1.toLocaleString()}–{distribution.q3.toLocaleString()} / {group.period}</p>
    <EvidenceList evidence={group.evidence} postings={postings} openPosting={openPosting} />
  </div>)}</div>;
}

function AnalysisReport({ analysis, postings, openPosting }: { analysis: MarketAnalysis; postings: RunPosting[]; openPosting: (id: string) => void }) {
  const [copyMessage, setCopyMessage] = useState('');
  const copyMarkdown = async () => {
    if (!analysis.markdown) return;
    try { await navigator.clipboard.writeText(analysis.markdown); setCopyMessage('Copied Markdown'); }
    catch { setCopyMessage('Could not copy Markdown'); }
  };
  const renderFinding = (item: { label: string; evidence: { jobId: string; quote: string }[]; postingCount?: number; confidence?: 'High' | 'Medium' | 'Low' }, key: string) => <article className="report-finding" key={key}>
    <h4>{item.label}</h4>
    {(item.postingCount !== undefined || item.confidence) && <p className="report-count">{item.postingCount !== undefined ? `${item.postingCount} postings` : ''}{item.confidence && <span className="report-tag">{item.confidence} confidence</span>}</p>}
    <EvidenceList evidence={item.evidence} postings={postings} openPosting={openPosting} />
  </article>;
  return <section className="run-report" aria-labelledby="run-report-title">
    <div className="run-report-heading"><h2 id="run-report-title">Market brief</h2>{analysis.markdown && <button className="markdown-copy" type="button" onClick={copyMarkdown} aria-label="Copy report as Markdown" title="Copy report as Markdown"><svg viewBox="0 0 20 20" aria-hidden="true"><rect x="7" y="7" width="9" height="10" rx="1.5"/><path d="M13 7V4.5A1.5 1.5 0 0 0 11.5 3h-7A1.5 1.5 0 0 0 3 4.5v8A1.5 1.5 0 0 0 4.5 14H7"/></svg></button>}</div>
    {copyMessage && <p className="copy-status" role="status">{copyMessage}</p>}
    <p className="run-report-brief">{analysis.brief}</p>
    <div className="run-outlook"><h3>Hiring outlook {analysis.hiringOutlook && <span className="report-tag">{analysis.hiringOutlook.label}</span>}</h3><p>{analysis.hiringOutlook?.reason ?? analysis.hiringDifficulty?.message ?? 'There is not enough comparable evidence to assess this market.'}</p>{analysis.hiringOutlook?.evidence && <EvidenceList evidence={analysis.hiringOutlook.evidence} postings={postings} openPosting={openPosting} />}</div>
    {analysis.skills.length > 0 && <section className="run-report-group"><h3>Skills in demand</h3>
      {analysis.skills.map((item) => renderFinding(item, `skill-${item.label}`))}
    </section>}
    {analysis.hiringPatterns.length > 0 && <section className="run-report-group"><h3>Hiring patterns</h3>
      {analysis.hiringPatterns.map((item) => renderFinding(item, `pattern-${item.label}`))}
    </section>}
    {analysis.salary.status === 'insufficient' && <p className="report-note">Insufficient comparable pay evidence.</p>}
    {analysis.salary.disclosure && <section className="run-report-group"><h3>Pay disclosure</h3>
      <article className="report-finding"><p>{analysis.salary.disclosure.reviewedPostingCount > 0 ? <>{analysis.salary.disclosure.disclosedPostingCount} of {analysis.salary.disclosure.reviewedPostingCount} postings with available text disclosed base pay{analysis.salary.disclosure.rate !== null ? ` (${new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 0 }).format(analysis.salary.disclosure.rate)})` : ''}.</> : 'No posting descriptions were available to assess pay disclosure.'}</p>
        <p className="report-count">Comparable pay: {analysis.salary.disclosure.comparablePostingCount} postings</p>
        <EvidenceList evidence={analysis.salary.disclosure.evidence} postings={postings} openPosting={openPosting} />
      </article>
    </section>}
    {analysis.salary.status === 'comparable' && analysis.salary.groups.length > 0 && <section className="run-report-group"><h3>Reported compensation</h3>
      {analysis.salary.groups.map((group, index) => <article className="report-finding" key={`${group.currency}-${group.period}-${index}`}>
        <h4>{group.currency} {group.minimum.toLocaleString()}–{group.maximum.toLocaleString()} / {group.period}</h4>
        <p className="report-count">Reported by {group.postingCount} postings{group.confidence && <span className="report-tag">{group.confidence} confidence</span>}</p><EvidenceList evidence={group.evidence} postings={postings} openPosting={openPosting} />
        <PayDistribution group={group} postings={postings} openPosting={openPosting} />
      </article>)}
    </section>}
    {analysis.hiringDifficulty?.status === 'insufficient' && <p className="report-note">{analysis.hiringDifficulty.message}</p>}
    {analysis.recommendations && <section className="run-report-group"><h3>Recommendations</h3>
      {analysis.recommendations.titles.map((item, index) => renderFinding(item, `title-${index}-${item.label}`))}
      {analysis.recommendations.payBands.map((group, index) => <article className="report-finding" key={`pay-band-${index}`}><h4>{group.currency} {group.minimum.toLocaleString()}–{group.maximum.toLocaleString()} / {group.period}</h4><p className="report-count">Reported by {group.postingCount} postings{group.confidence && <span className="report-tag">{group.confidence} confidence</span>}</p><EvidenceList evidence={group.evidence} postings={postings} openPosting={openPosting} /><PayDistribution group={group} postings={postings} openPosting={openPosting} /></article>)}
      {analysis.recommendations.topSkills.map((item, index) => renderFinding(item, `top-skill-${index}-${item.label}`))}
    </section>}
    {analysis.runNotes && <section className="run-report-group"><h3>Run notes</h3><p className="report-count">{analysis.runNotes.postingCount} postings reviewed{analysis.runNotes.morePagesAvailable ? ' · more results available' : ''}</p>
      {analysis.runNotes.keywords && <p>Search terms: {analysis.runNotes.keywords}</p>}{analysis.runNotes.markets.length > 0 && <p>Markets: {analysis.runNotes.markets.join(', ')}</p>}
      {analysis.runNotes.clarifications.map((item, index) => <p key={`clarification-${index}`}>You clarified: {item.answer}</p>)}
      {analysis.runNotes.assumptions.length > 0 && <ul>{analysis.runNotes.assumptions.map((item, index) => <li key={`assumption-${index}`}>{item}</li>)}</ul>}
    </section>}
  </section>;
}

export default function RunDetail({ run, onAnswer, onMore, moreBusy = false, replaying = false }: { run: RunDetailData; onAnswer?: (answer: string | Record<string, string>) => Promise<void> | void; onMore?: () => void; moreBusy?: boolean; replaying?: boolean }) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [gridOpen, setGridOpen] = useState(false);
  const [answer, setAnswer] = useState('');
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [answering, setAnswering] = useState(false);
  const clarificationDialog = useRef<HTMLDialogElement>(null);
  const queueRef = useRef<HTMLDivElement>(null);
  const queuePositions = useRef(new Map<string, number>());
  const [queueWidth, setQueueWidth] = useState(0);
  const [visibleIds, setVisibleIds] = useState<Set<string>>(() => new Set(run.postings.map(({ id }) => id)));
  const knownIds = useRef(new Set(run.postings.map(({ id }) => id)));
  const pendingIds = useRef<string[]>([]);
  const revealTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    const node = queueRef.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => setQueueWidth(entry.contentRect.width));
    observer.observe(node);
    return () => observer.disconnect();
  }, [run.postings.length > 0]);

  useEffect(() => {
    const additions = run.postings.filter(({ id }) => !knownIds.current.has(id));
    if (replaying) {
      if (revealTimer.current !== undefined) window.clearTimeout(revealTimer.current);
      revealTimer.current = undefined;
      pendingIds.current = [];
      run.postings.forEach(({ id }) => knownIds.current.add(id));
      setVisibleIds(new Set(run.postings.map(({ id }) => id)));
      return;
    }
    if (!additions.length) return;
    additions.forEach(({ id }) => knownIds.current.add(id));
    pendingIds.current.push(...additions.map(({ id }) => id).reverse());
    const revealNext = () => {
      const id = pendingIds.current.shift();
      if (!id) { revealTimer.current = undefined; return; }
      setVisibleIds((ids) => new Set(ids).add(id));
      revealTimer.current = window.setTimeout(revealNext, 1000);
    };
    if (revealTimer.current === undefined) revealNext();
  }, [run.postings, replaying]);

  useEffect(() => () => { if (revealTimer.current !== undefined) window.clearTimeout(revealTimer.current); }, []);

  const visiblePostings = run.postings.filter(({ id }) => visibleIds.has(id));
  const cardWidth = 192;
  const overflowWidth = 90;
  const fitCount = queueWidth ? Math.max(1, Math.floor((queueWidth + 12) / (cardWidth + 12))) : 1;
  const shownCount = visiblePostings.length > fitCount ? Math.max(1, Math.floor((queueWidth - overflowWidth) / (cardWidth + 12))) : visiblePostings.length;
  const queuePostings = visiblePostings.slice(0, shownCount);
  const overflowCount = visiblePostings.length - queuePostings.length;
  const highlights = postingHighlights(run.status === 'completed' ? run.analysis : null);
  const clarification = run.questions;
  const clarificationReady = clarification?.fields?.length ? clarification.fields.every(({ id }) => Boolean(answers[id]?.trim())) : Boolean(answer.trim());
  const progressLabel = ({
    planning: 'Planning your search',
    searching: 'Searching for matching roles',
    analysing: 'Reviewing job postings',
    summarizing: 'Writing the brief',
  } as Partial<Record<RunActivity['phase'], string>>)[run.status];
  useEffect(() => {
    const dialog = clarificationDialog.current;
    if (!dialog) return;
    if (clarification && !dialog.open) {
      dialog.showModal();
      if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        const duration = Number.parseFloat(getComputedStyle(dialog).getPropertyValue('--queue-motion-ms'));
        dialog.animate([{ opacity: 0, scale: '.985' }, { opacity: 1, scale: '1' }], { duration, easing: 'ease-out' });
      }
    } else if (!clarification && dialog.open) dialog.close();
  }, [clarification]);

  useLayoutEffect(() => {
    const cards = queueRef.current?.querySelectorAll<HTMLButtonElement>('.posting-queue-card');
    if (!cards) return;
    const previous = queuePositions.current;
    const current = new Map<string, number>();
    const shouldSlide = !replaying && !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const duration = Number.parseFloat(getComputedStyle(queueRef.current!).getPropertyValue('--queue-motion-ms'));
    for (const card of cards) {
      const left = card.offsetLeft;
      const oldLeft = previous.get(card.id);
      current.set(card.id, left);
      if (shouldSlide && oldLeft !== undefined && left > oldLeft) {
        card.animate([{ translate: `${oldLeft - left}px 0` }, { translate: '0 0' }], {
          duration,
          easing: 'ease-out',
        });
      }
    }
    queuePositions.current = current;
  });

  return <main className="run-workspace">
    <header className="run-topline">
      <a className="run-back-link" href="/#runs"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m12.5 4.5-5.5 5.5 5.5 5.5" /></svg>All runs</a>
    </header>

    <div className="run-detail-grid">
      <section className="run-brief" aria-labelledby="run-title">
        <h1 id="run-title">{run.title}</h1>
        {progressLabel && <p className="run-progress-status" role="status"><span className="analysis-loader" aria-hidden="true" />{progressLabel}</p>}
        {clarification && <button className="broaden-action" type="button" onClick={() => clarificationDialog.current?.showModal()}>Answer questions</button>}
        <p className="run-brief-summary">{run.description}</p>
        {run.analysis?.observedDemand && <section className="demand-summary" aria-label="Observed job demand"><p className="demand-totals"><strong>{run.analysis.observedDemand.postingCount}</strong> postings <span>·</span> <strong>{run.analysis.observedDemand.employerCount}</strong> employers</p>
          {(run.analysis.observedDemand.datedPostingCount !== undefined || run.analysis.observedDemand.unknownDateCount !== undefined) && <p className="demand-dates">{run.analysis.observedDemand.datedPostingCount ?? 0} postings with reported dates{run.analysis.observedDemand.unknownDateCount ? ` · ${run.analysis.observedDemand.unknownDateCount} without a date` : ''}{run.analysis.observedDemand.earliestPostedAt && run.analysis.observedDemand.latestPostedAt ? ` · ${new Date(`${run.analysis.observedDemand.earliestPostedAt}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: 'UTC' })}–${new Date(`${run.analysis.observedDemand.latestPostedAt}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: 'UTC' })}` : ''}</p>}
          {!!run.analysis.observedDemand.topEmployers?.length && <ul className="demand-employers">{run.analysis.observedDemand.topEmployers.map((employer) => <li key={employer.name}><span>{employer.name}</span><span>{employer.postingCount}</span></li>)}</ul>}
        </section>}
        {run.error && <p className="run-inline-message run-inline-error" role="alert">{run.error}</p>}
      </section>
    </div>

    <dialog ref={clarificationDialog} className="clarification-dialog" aria-labelledby="clarification-title" onClick={(event) => { if (event.target === clarificationDialog.current) clarificationDialog.current?.close(); }}>
      <form onSubmit={async (event) => { event.preventDefault(); if (!clarificationReady || !onAnswer) return; setAnswering(true); try { await onAnswer(clarification?.fields?.length ? answers : answer.trim()); setAnswer(''); setAnswers({}); } catch { /* The run displays the request error. */ } finally { setAnswering(false); } }}>
        <div className="clarification-title-block"><h2 id="clarification-title">Clarify hiring request</h2>{!clarification?.fields?.length && clarification?.questions.map((question) => <p key={question}>{question}</p>)}</div>
        <div className="clarification-fields">{clarification?.fields?.length ? clarification.fields.map((field) => <label key={field.id}>{field.label}{field.type === 'select' ? <select required value={answers[field.id] ?? ''} onChange={(event) => setAnswers((current) => ({ ...current, [field.id]: event.target.value }))}><option value="" disabled>Select an option</option>{field.options.map((option) => <option key={option} value={option}>{option}</option>)}</select> : <input required value={answers[field.id] ?? ''} onChange={(event) => setAnswers((current) => ({ ...current, [field.id]: event.target.value }))} />}</label>) : <label>Your answer<input autoFocus value={answer} onChange={(event) => setAnswer(event.target.value)} /></label>}</div>
        {run.error && <p className="run-inline-message run-inline-error" role="alert">{run.error}</p>}
        <div className="clarification-actions"><button type="button" className="clarification-dismiss" onClick={() => clarificationDialog.current?.close()}>Close</button><button type="submit" disabled={!clarificationReady || answering}>{answering && <span className="analysis-loader" aria-hidden="true" />}{answering ? 'Continuing…' : 'Continue search'}</button></div>
      </form>
    </dialog>

    <section className="run-postings" aria-labelledby="run-postings-title">
      <div className="run-postings-heading"><div><h2 id="run-postings-title">Matching roles</h2></div></div>
      {run.postings.length ? <div className="posting-queue" ref={queueRef} aria-label="Matching job postings">
        {queuePostings.map((posting) => <button className="posting-queue-card" type="button" id={`posting-${encodeURIComponent(posting.id)}`} key={posting.id} onClick={() => setSelectedId(posting.id)} aria-haspopup="dialog" aria-label={`Open ${posting.title} at ${posting.employer}`}>
          <span className="posting-card-topline">{posting.source ?? 'Employer posting'}</span>
          <span className="posting-card-title">{renderHighlights(posting.title, highlightRanges(posting.title, posting.id, highlights))}</span>
          <PostingPreview posting={posting} highlights={highlights} />
          <span className="posting-card-employer"><EmployerMark posting={posting} /><span>{posting.employer}<small>{posting.location}</small></span><svg className="posting-card-arrow" viewBox="0 0 20 20" aria-hidden="true"><path d="m7.5 4.5 5.5 5.5-5.5 5.5" /></svg></span>
        </button>)}
        {overflowCount > 0 && <button className="posting-queue-more" type="button" onClick={() => { setSelectedId(null); setGridOpen(true); }} aria-label={`Open all ${visiblePostings.length} matching roles`}>+{overflowCount}</button>}
      </div> : <p className="run-postings-empty">Postings will appear here as they’re found.</p>}
      {run.skills.length > 0 && <ul className="skill-badges" aria-label="Observed skills">{run.skills.map((skill) => <SkillBadge key={skill.key} skill={skill} logoUrl={run.postings.find(({ id }) => id === skill.jobId)?.logoUrl} />)}</ul>}
      {run.status === 'completed' && run.hasMore && onMore && <button className="broaden-action" type="button" disabled={moreBusy} onClick={onMore}>{moreBusy ? 'Looking for more…' : 'Load more postings'}</button>}
    </section>
    {run.analysis && <AnalysisReport analysis={run.analysis} postings={run.postings} openPosting={setSelectedId} />}
    <PostingDialog postings={visiblePostings} selectedId={selectedId} grid={gridOpen} highlights={highlights} onReadMore={(id) => { setGridOpen(false); setSelectedId(id); }} onClose={() => { setSelectedId(null); setGridOpen(false); }} />
  </main>;
}
