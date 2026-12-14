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

function SkillBadge({ skill }: { skill: RunSkill }) {
  return <li className="skill-badge" key={skill.key}>
    {skill.postingCount > 1 && <strong>{skill.postingCount}</strong>}
    <span>{skill.label}</span>
  </li>;
}

type Evidence = { jobId: string; quote: string };
type OpenPosting = (id: string, quote?: string, findingId?: string) => void;
type Highlight = { findingId: string; quote?: string };
type PostingHighlights = {
  quotes: Map<string, Highlight[]>;
  skills: RegExp | null;
  skillFindings: Map<string, string>;
};
type HighlightRange = Highlight & { start: number; end: number };

function findingId(kind: string, value: string | number) {
  return `brief-${kind}-${encodeURIComponent(value)}`;
}

function PostingDialog({ postings, selectedId, selectedQuote, selectedFinding, grid, gridTitle = 'Matching roles', highlights, onClose, onOpenPosting }: { postings: RunPosting[]; selectedId: string | null; selectedQuote?: string; selectedFinding?: string; grid: boolean; gridTitle?: string; highlights: PostingHighlights; onClose: () => void; onOpenPosting: (id: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    if ((selectedId || grid) && dialog.current) {
      const wasClosed = !dialog.current.open;
      if (wasClosed) dialog.current.showModal();
      const passage = Array.from(dialog.current.querySelectorAll<HTMLElement>('[data-quote]'))
        .find((mark) => mark.dataset.quote === selectedQuote);
      if (passage) {
        passage.focus({ preventScroll: true });
        passage.scrollIntoView({ block: 'center' });
      } else if (selectedId && !grid) {
        dialog.current.querySelector<HTMLButtonElement>('.posting-dialog-header .icon-button')?.focus({ preventScroll: true });
      } else {
        dialog.current.querySelector('.posting-dialog-body')?.scrollTo(0, 0);
      }
      if (wasClosed && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        const duration = Number.parseFloat(getComputedStyle(dialog.current).getPropertyValue('--queue-motion-ms'));
        dialog.current.animate([{ opacity: 0, scale: '.985' }, { opacity: 1, scale: '1' }], { duration, easing: 'ease-out' });
      }
    }
    else if (dialog.current?.open) dialog.current.close();
  }, [selectedId, selectedQuote, selectedFinding, grid]);

  useEffect(() => () => { if (dialog.current?.open) dialog.current.close(); }, []);

  function openFinding(id: string) {
    dialog.current?.close();
    requestAnimationFrame(() => {
      const finding = document.getElementById(id);
      finding?.focus({ preventScroll: true });
      finding?.scrollIntoView({ block: 'start' });
    });
  }

  return <dialog ref={dialog} className={`posting-dialog${grid ? ' is-grid' : ' is-single'}`} aria-labelledby={grid ? 'posting-dialog-title' : undefined} aria-label={grid ? undefined : 'Job posting'} onClose={onClose} onClick={(event) => {
    if (event.target === dialog.current) dialog.current?.close();
  }}>
    <header className="posting-dialog-header">
      {grid && <h2 id="posting-dialog-title">{gridTitle}</h2>}
      <button className="icon-button" type="button" aria-label="Close posting" onClick={() => dialog.current?.close()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" /></svg>
      </button>
    </header>
    <div className="posting-dialog-body">
      <div className="posting-dialog-grid">{grid ? postings.map((posting) => {
        return <button className="posting-dialog-compact" type="button" key={posting.id} onClick={() => onOpenPosting(posting.id)} aria-haspopup="dialog" aria-label={`Open ${posting.title} at ${posting.employer}`}>
          <span className="posting-card-topline">{posting.source ?? 'Employer posting'}</span>
          <span className="posting-card-title">{renderHighlights(posting.title, highlightRanges(posting.title, posting.id, highlights, selectedQuote, selectedFinding))}</span>
          <PostingPreview posting={posting} highlights={highlights} />
          <span className="posting-card-employer"><EmployerMark posting={posting} /><span className="posting-card-employer-copy">{posting.employer}<small>{posting.location}</small></span></span>
        </button>;
      }) : postings.filter((posting) => posting.id === selectedId).map((posting) => {
        const href = safeHref(posting.url);
        return <article className="posting-dialog-card" key={posting.id} id={`source-${posting.id}`} tabIndex={-1}>
          <header className="posting-dialog-card-head"><EmployerMark posting={posting} /><div><h3>{renderHighlights(posting.title, highlightRanges(posting.title, posting.id, highlights, selectedQuote, selectedFinding), openFinding)}</h3><p>{[posting.employer, posting.location].filter(Boolean).join(' · ')}</p></div></header>
          <div className="posting-dialog-card-copy">{posting.description
            ? <p>{renderHighlights(posting.description, highlightRanges(posting.description, posting.id, highlights, selectedQuote, selectedFinding), openFinding)}</p>
            : <p className="posting-content-missing">Posting text is unavailable.{href && ' The original posting may have more details.'}</p>}</div>
          <footer className="posting-dialog-card-foot"><span>{posting.source ?? posting.employer}{posting.publishedAt ? ` · ${new Date(posting.publishedAt).toLocaleDateString(undefined, { dateStyle: 'medium' })}` : ''}</span>{href && <a className="scout-secondary view-posting" href={href} target="_blank" rel="noreferrer">View <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 4h9v9M16 4 8 12M14 11v5H4V6h5" /></svg></a>}</footer>
        </article>;
      })}</div>
    </div>
  </dialog>;
}

function postingHighlights(analysis?: MarketAnalysis | null): PostingHighlights {
  const quotes = new Map<string, Highlight[]>();
  const skillFindings = new Map<string, string>();
  if (!analysis) return { quotes, skills: null, skillFindings };

  function addEvidence(evidence: Evidence[], id: string) {
    for (const { jobId, quote } of evidence) {
      if (!quote.trim()) continue;
      const entries = quotes.get(jobId) ?? [];
      entries.push({ quote, findingId: id });
      quotes.set(jobId, entries);
    }
  }
  function addSkill(item: { label: string; evidence: Evidence[] }, id: string) {
    const label = item.label.trim().toLowerCase();
    if (label && !skillFindings.has(label)) skillFindings.set(label, id);
    addEvidence(item.evidence, id);
  }

  analysis.skills.forEach((item) => addSkill(item, findingId('skill', item.label)));
  analysis.hiringPatterns.forEach((item) => addEvidence(item.evidence, findingId('pattern', item.label)));
  analysis.salary.groups.forEach((group, index) => addEvidence(group.evidence, findingId('pay', index)));
  if (analysis.salary.disclosure) addEvidence(analysis.salary.disclosure.evidence, findingId('disclosure', 0));
  analysis.reportDimensions?.workArrangements.forEach((item, index) => addEvidence(item.evidence, findingId('arrangement', index)));
  analysis.reportDimensions?.qualifications.forEach((item, index) => {
    addEvidence(item.requiredEvidence, findingId('qualification-required', index));
    addEvidence(item.preferredEvidence, findingId('qualification-preferred', index));
  });
  analysis.reportDimensions?.experienceByRoleLevel?.forEach((item, index) => addEvidence(item.evidence, findingId('experience', index)));
  if (analysis.hiringOutlook?.evidence) addEvidence(analysis.hiringOutlook.evidence, findingId('outlook', 0));
  analysis.recommendations?.titles.forEach((item, index) => addEvidence(item.evidence, findingId('title', index)));

  const terms = [...skillFindings.keys()].sort((left, right) => right.length - left.length)
    .map((label) => label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const skills = terms.length
    ? new RegExp(`(?<![\\p{L}\\p{N}_])(?:${terms.join('|')})(?![\\p{L}\\p{N}_])`, 'giu')
    : null;
  return { quotes, skills, skillFindings };
}

function highlightRanges(text: string, jobId: string, highlights: PostingHighlights, selectedQuote?: string, selectedFinding?: string): HighlightRange[] {
  const ranges: HighlightRange[] = [];
  for (const highlight of highlights.quotes.get(jobId) ?? []) {
    const quote = highlight.quote;
    if (!quote) continue;
    for (let start = text.indexOf(quote); start >= 0; start = text.indexOf(quote, start + quote.length)) {
      ranges.push({ ...highlight, start, end: start + quote.length });
    }
  }
  const priority = (range: HighlightRange) => {
    if (!range.quote) return 0;
    return range.quote === selectedQuote && range.findingId === selectedFinding ? 2 : 1;
  };
  if (highlights.skills) {
    for (const match of text.matchAll(highlights.skills)) {
      const finding = highlights.skillFindings.get(match[0].toLowerCase());
      if (finding) ranges.push({ findingId: finding, start: match.index, end: match.index + match[0].length });
    }
  }
  const visible: HighlightRange[] = [];
  for (const range of ranges.sort((left, right) => priority(right) - priority(left) || left.start - right.start || right.end - left.end)) {
    if (!visible.some((item) => item.start < range.end && range.start < item.end)) visible.push(range);
  }
  return visible.sort((left, right) => left.start - right.start);
}

function renderHighlights(text: string, ranges: HighlightRange[], openFinding?: (id: string) => void) {
  if (!ranges.length) return text;
  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  for (const span of ranges) {
    if (span.start > cursor) nodes.push(text.slice(cursor, span.start));
    const hint = span.quote ? 'Cited in brief' : 'Mentioned in brief';
    const phrase = text.slice(span.start, span.end);
    const mark = <mark className="posting-evidence-mark" key={span.start}>{phrase}</mark>;
    nodes.push(openFinding
      ? <a className="posting-evidence-link" key={span.start} href={`#${encodeURIComponent(span.findingId)}`} data-quote={span.quote} data-hint={hint} aria-label={`${phrase}. ${hint}`}
        onClick={(event) => { event.preventDefault(); openFinding(span.findingId); }}>{mark}</a>
      : mark);
    cursor = span.end;
  }
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

const sentences = new Intl.Segmenter(undefined, { granularity: 'sentence' });

function PostingPreview({ posting, highlights }: { posting: RunPosting; highlights: PostingHighlights }) {
  if (!posting.description) return null;
  const original = posting.description;
  const leading = original.match(/^(?:[ \t]*\r?\n)+/)?.[0].length ?? 0;
  const description = original.slice(leading);
  const match = highlightRanges(description, posting.id, highlights)[0];
  const segments = sentences.segment(description);
  const first = segments.containing(match?.start ?? 0);
  const last = match ? segments.containing(match.end - 1) : first;
  const text = first && last ? description.slice(first.index, last.index + last.segment.length).trim() : '';
  if (!text) return null;
  return <span className="posting-card-preview">{renderHighlights(text, highlightRanges(text, posting.id, highlights))}</span>;
}

function SourceCitation({ posting, onOpen }: { posting: RunPosting; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  return <button className="source-citation" type="button" title={posting.employer} onClick={onOpen} aria-haspopup="dialog" aria-label={`Open source posting: ${posting.title} at ${posting.employer}`}>
    {posting.logoUrl && !failed && <img src={posting.logoUrl} alt="" onError={() => setFailed(true)} />}
    <span>{posting.employer}</span>
  </button>;
}

function CitationList({ matched, evidence, openPosting, target, label, onShowSources, className = 'report-evidence' }: { matched: RunPosting[]; evidence: Evidence[]; openPosting?: OpenPosting; target: string; label: string; onShowSources: (sources: RunPosting[], label: string) => void; className?: string }) {
  const listRef = useRef<HTMLUListElement>(null);
  const measureRef = useRef<HTMLSpanElement>(null);
  const [visibleCount, setVisibleCount] = useState(0);
  useEffect(() => {
    const list = listRef.current;
    const measure = measureRef.current;
    if (!list || !measure) return;
    const update = () => {
      const gap = Number.parseFloat(getComputedStyle(list).columnGap) || 0;
      const available = list.clientWidth;
      const more = measure.querySelector<HTMLElement>('[data-more]');
      const chips = Array.from(measure.children).slice(0, matched.length) as HTMLElement[];
      let count = 0;
      let used = 0;
      for (const chip of chips) {
        const remaining = matched.length - count - 1;
        if (more) more.textContent = `+${remaining}`;
        const moreWidth = remaining ? more?.getBoundingClientRect().width ?? 0 : 0;
        const next = used + (count ? gap : 0) + chip.getBoundingClientRect().width;
        if (next + (remaining ? gap + moreWidth : 0) > available) break;
        used = next;
        count += 1;
      }
      setVisibleCount(count);
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(list);
    observer.observe(measure);
    Array.from(measure.children).forEach((child) => observer.observe(child));
    return () => observer.disconnect();
  }, [matched.length, label]);
  const visible = matched.slice(0, visibleCount);
  const hidden = matched.slice(visibleCount);
  if (!matched.length || !openPosting) return null;
  return <><ul className={className} ref={listRef} aria-label={`Sources for ${label}`}>
    {visible.map((posting) => <li key={posting.id}><SourceCitation posting={posting} onOpen={() => openPosting(posting.id, evidence.find(({ jobId }) => jobId === posting.id)?.quote, target)} /></li>)}
    {hidden.length > 0 && <li><button type="button" className="finding-sources-more" onClick={() => onShowSources(hidden, label)} aria-haspopup="dialog" aria-label={`Show ${hidden.length} more sources for ${label}`}>+{hidden.length}</button></li>}
  </ul><span className="citation-measure" ref={measureRef} aria-hidden="true">
    {matched.map((posting) => <span className="source-citation citation-measure-chip" key={posting.id}>{posting.logoUrl && <img src={posting.logoUrl} alt="" />}<span>{posting.employer}</span></span>)}
    <span className="finding-sources-more citation-measure-chip" data-more>+{matched.length}</span>
  </span></>;
}

function EvidenceList({ evidence, postings, openPosting, target, label, onShowSources }: { evidence: Evidence[]; postings: RunPosting[]; openPosting?: OpenPosting; target: string; label: string; onShowSources: (sources: RunPosting[], label: string) => void }) {
  if (!openPosting) return null;
  const sources = new Set(evidence.map(({ jobId }) => jobId));
  const matched = postings.filter(({ id }) => sources.has(id));
  if (!matched.length) return null;
  return <CitationList matched={matched} evidence={evidence} openPosting={openPosting} target={target} label={label} onShowSources={onShowSources} />;
}

function FindingRow({ label, evidence, postings, openPosting, target, onShowSources }: { label: string; evidence: Evidence[]; postings: RunPosting[]; openPosting?: OpenPosting; target: string; onShowSources: (sources: RunPosting[], label: string) => void }) {
  const matched = openPosting ? postings.filter((posting) => evidence.some(({ jobId }) => jobId === posting.id)) : [];
  return <article className="report-finding report-finding-row" id={target} tabIndex={-1}>
    <div className="finding-row-content">
      <h3>{label}</h3>
      {matched.length > 0 && <CitationList matched={matched} evidence={evidence} openPosting={openPosting} target={target} label={label} onShowSources={onShowSources} className="finding-row-sources" />}
    </div>
  </article>;
}

function PayDistribution({ group }: { group: MarketAnalysis['salary']['groups'][number] }) {
  const [showDetails, setShowDetails] = useState(true);
  const currencyFormat = new Intl.NumberFormat(group.currency === 'INR' ? 'en-IN' : undefined, { style: 'currency', currency: group.currency, minimumFractionDigits: 0, maximumFractionDigits: 2 });
  const format = (amount: number) => currencyFormat.format(amount);
  const formatHeadline = (amount: number) => {
    if (group.currency === 'INR' && amount >= 10000000) {
      return `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 }).format(amount / 10000000)} crore`;
    }
    if (group.currency === 'INR' && amount >= 100000) {
      return `₹${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 }).format(amount / 100000)} lakh`;
    }
    return currencyFormat.format(amount);
  };
  const observedRange = `${format(group.minimum)}–${format(group.maximum)}`;
  const typicalRange = group.lowerBoundDistribution && group.upperBoundDistribution
    ? `${formatHeadline(group.lowerBoundDistribution.median)}–${formatHeadline(group.upperBoundDistribution.median)}`
    : null;
  const intervals = [
    ['Starting offers', group.lowerBoundDistribution],
    ['Top offers', group.upperBoundDistribution],
  ] as const;
  const availableIntervals = intervals.flatMap(([label, distribution]) => distribution ? [{ label, distribution }] : []);
  const axisMinimum = Math.min(...availableIntervals.map(({ distribution }) => distribution.q1));
  const axisMaximum = Math.max(...availableIntervals.map(({ distribution }) => distribution.q3));
  const axisRange = axisMaximum - axisMinimum;
  const axisPosition = (amount: number) => axisRange ? `${((amount - axisMinimum) / axisRange) * 100}%` : '50%';
  return <>
    <p className="pay-typical"><strong>{typicalRange ? 'Typical advertised pay' : 'Advertised range'}</strong><span>{typicalRange ? `${typicalRange} per ${group.period}` : `${observedRange} per ${group.period}`}</span></p>
    {showDetails && availableIntervals.length > 0 && <div className="pay-distributions">
      <div className="pay-interval-chart" role="img" aria-label={`Middle 50% of advertised pay per ${group.period}. ${availableIntervals.map(({ label, distribution }) => `${label}: ${format(distribution.q1)} to ${format(distribution.q3)}, middle value ${format(distribution.median)}`).join('. ')}.`}>
        <p className="report-count">Middle 50% of advertised amounts · Dot marks the median</p>
        {availableIntervals.map(({ label, distribution }) => <div className="pay-interval-row" key={label}>
          <span className="pay-interval-label">{label}</span>
          <span className="pay-interval-track" aria-hidden="true">
            <span className="pay-interval-range" style={{ left: axisPosition(distribution.q1), width: `${axisRange ? ((distribution.q3 - distribution.q1) / axisRange) * 100 : 0}%` }} />
            <span className="pay-interval-median" style={{ left: axisPosition(distribution.median) }} />
          </span>
          <span className="pay-interval-values">{format(distribution.q1)}–{format(distribution.q3)}</span>
        </div>)}
      </div>
    </div>}
    {availableIntervals.length > 0 && <button type="button" className="pay-detail-toggle" aria-expanded={showDetails} onClick={() => setShowDetails((open) => !open)}>{showDetails ? 'Hide range details' : 'Show range details'}</button>}
    {showDetails && availableIntervals.length > 0 && <p className="report-count">Full advertised range · {observedRange}</p>}
  </>;
}

function PayDisclosureChart({ disclosure }: { disclosure: NonNullable<MarketAnalysis['salary']['disclosure']> }) {
  const { reviewedPostingCount, disclosedPostingCount, comparablePostingCount } = disclosure;
  if (!reviewedPostingCount) return null;
  const segments = [
    { label: 'Comparable pay', count: comparablePostingCount, tone: 'comparable' },
    { label: 'Pay disclosed, not comparable', count: disclosedPostingCount - comparablePostingCount, tone: 'disclosed' },
    { label: 'No pay found', count: reviewedPostingCount - disclosedPostingCount, tone: 'missing' },
  ];
  return <div className="pay-disclosure-chart">
    <p className="pay-disclosure-line">{disclosedPostingCount} of {reviewedPostingCount} ads disclosed pay</p>
    <div className="pay-disclosure-bar" aria-hidden="true">{segments.map(({ count, tone }) => <span key={tone} className={tone} style={{ flexGrow: count }} />)}</div>
    <ul className="pay-disclosure-strip" aria-label="Pay disclosure counts">{segments.map(({ label, count, tone }) => (
      <li key={tone}><span className={tone} aria-hidden="true" /><strong>{count}</strong> {label}</li>
    ))}</ul>
  </div>;
}

function PayDisclosureQuotes({ analysis, postings, openPosting, onShowSources }: { analysis: MarketAnalysis; postings: RunPosting[]; openPosting?: OpenPosting; onShowSources: (sources: RunPosting[], label: string) => void }) {
  const evidence = analysis.salary.disclosure?.evidence ?? [];
  const comparableJobIds = new Set(analysis.salary.groups.flatMap((group) => group.evidence.map(({ jobId }) => jobId)));
  if (!evidence.length) return null;
  return <ul className="pay-disclosure-quotes" aria-label="Quoted pay disclosures">{evidence.map((item, index) => {
    const posting = postings.find(({ id }) => id === item.jobId);
    const unused = !comparableJobIds.has(item.jobId);
    const label = posting ? `${posting.employer}${posting.title ? ` · ${posting.title}` : ''}` : 'Source posting';
    const target = findingId('disclosure', index);
    return <li id={target} tabIndex={-1} key={`${item.jobId}-${index}`}>
      {unused && <span className="disclosure-unused">Not used in a comparable group</span>}
      <blockquote>{item.quote}</blockquote>
      {posting && <EvidenceList evidence={[item]} postings={[posting]} openPosting={openPosting} target={target} label={label} onShowSources={onShowSources} />}
    </li>;
  })}</ul>;
}

function AnalysisReport({ analysis, postings, openPosting, hideCitations, toggleCitations, onShowSources, runId }: { analysis: MarketAnalysis; postings: RunPosting[]; openPosting?: OpenPosting; hideCitations: boolean; toggleCitations: () => void; onShowSources: (sources: RunPosting[], label: string) => void; runId: string }) {
  const [copyMessage, setCopyMessage] = useState('');
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(analysis.markdown ?? '');
  const [jobDescription, setJobDescription] = useState(analysis.jobDescription ?? '');
  const jobDescriptionStorageKey = `talent-market-scout-run-job-description:${runId}`;
  const [editingJobDescription, setEditingJobDescription] = useState(false);
  const [jobDescriptionMessage, setJobDescriptionMessage] = useState('');
  const reportRef = useRef<HTMLElement>(null);
  const previousFindingPositions = useRef(new Map<string, DOMRect>());
  const findingTransitions = useRef(new Map<HTMLElement, Animation>());
  const findingRowsClass = `finding-rows${hideCitations ? ' is-uncited' : ''}`;
  const toggleReportCitations = () => {
    const rows = reportRef.current?.querySelectorAll<HTMLElement>('.skills-report .report-finding-row, .hiring-patterns-report .report-finding-row') ?? [];
    previousFindingPositions.current = new Map(Array.from(rows, (row) => [row.id, row.getBoundingClientRect()]));
    toggleCitations();
  };
  useLayoutEffect(() => {
    const report = reportRef.current;
    if (!report) return;
    for (const transition of findingTransitions.current.values()) transition.cancel();
    findingTransitions.current.clear();
    const items = Array.from(report.querySelectorAll<HTMLElement>('.skills-report .report-finding-row, .hiring-patterns-report .report-finding-row'));
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      const duration = Number.parseFloat(getComputedStyle(report).getPropertyValue('--queue-motion-ms'));
      for (const item of items) {
        const previous = previousFindingPositions.current.get(item.id);
        if (!previous) continue;
        const current = item.getBoundingClientRect();
        const x = previous.left - current.left;
        const y = previous.top - current.top;
        if (x || y) {
          const transition = item.animate(
            [{ transform: `translate(${x}px, ${y}px)` }, { transform: 'translate(0, 0)' }],
            { duration, easing: 'ease-out' },
          );
          findingTransitions.current.set(item, transition);
        }
      }
    }
    previousFindingPositions.current.clear();
  }, [hideCitations]);
  useEffect(() => { setDraft(analysis.markdown ?? ''); setEditing(false); }, [analysis.markdown]);
  useEffect(() => {
    let local = null;
    try { local = localStorage.getItem(jobDescriptionStorageKey); }
    catch { /* Editing and copying still work when browser storage is unavailable. */ }
    setJobDescription(local ?? analysis.jobDescription ?? '');
    setEditingJobDescription(false);
    setJobDescriptionMessage('');
  }, [jobDescriptionStorageKey, analysis.jobDescription]);
  const updateJobDescription = (value: string) => {
    setJobDescription(value);
    setJobDescriptionMessage('');
    try { localStorage.setItem(jobDescriptionStorageKey, value); }
    catch { setJobDescriptionMessage('Browser storage is unavailable. Copy the draft before closing this page.'); }
  };
  const copyMarkdown = async () => {
    if (!analysis.markdown) return;
    try { await navigator.clipboard.writeText(draft); setCopyMessage('Copied Markdown'); }
    catch { setCopyMessage('Could not copy Markdown'); }
  };
  const copyJobDescription = async () => {
    if (!jobDescription) return;
    try { await navigator.clipboard.writeText(jobDescription); setJobDescriptionMessage('Copied job description'); }
    catch { setJobDescriptionMessage('Could not copy job description'); }
  };
  const renderFinding = (item: { label: string; evidence: { jobId: string; quote: string }[]; postingCount?: number; confidence?: 'High' | 'Medium' | 'Low' }, key: string) => <article className="report-finding" id={key} tabIndex={-1} key={key}>
    <h4>{item.label}</h4>
    {item.postingCount !== undefined && <p className="report-count">Used in {item.postingCount} {item.postingCount === 1 ? 'job ad' : 'job ads'}</p>}
    <EvidenceList evidence={item.evidence} postings={postings} openPosting={openPosting} target={key} label={item.label} onShowSources={onShowSources} />
  </article>;
  const outlookJobIds = new Set((analysis.hiringOutlook?.evidence ?? []).map(({ jobId }) => jobId));
  const outlookPatternSupport = analysis.hiringPatterns.map((pattern) => ({
    label: pattern.label,
    count: new Set(pattern.evidence.map(({ jobId }) => jobId).filter((jobId) => outlookJobIds.has(jobId))).size,
  })).filter(({ count }) => count > 0);
  const outlookPostingCount = outlookJobIds.size;
  const experienceRows = analysis.reportDimensions?.experienceByRoleLevel ?? [];
  const experienceMaximum = Math.max(0, ...experienceRows.map(({ maximumYears }) => maximumYears));
  const experiencePosition = (years: number) => experienceMaximum ? (years / experienceMaximum) * 100 : 0;
  return <section ref={reportRef} className="run-report" aria-labelledby="run-report-title">
    <div className="run-report-heading">
      <h2 id="run-report-title">Market brief</h2>
      <div className="run-report-actions">
        <label className="citation-switch">
          <input type="checkbox" role="switch" checked={!hideCitations} onChange={toggleReportCitations} />
          <span className="citation-switch-track" aria-hidden="true" />
          <span>Show citations</span>
        </label>
        {analysis.markdown && <button type="button" className="scout-secondary" aria-expanded={editing} onClick={() => setEditing((open) => !open)}>{editing ? 'Done editing' : 'Edit brief'}</button>}
        {analysis.markdown && <button className="markdown-copy" type="button" onClick={copyMarkdown} aria-label="Copy report as Markdown" title="Copy report as Markdown">
          <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="7" y="7" width="9" height="10" rx="1.5"/><path d="M13 7V4.5A1.5 1.5 0 0 0 11.5 3h-7A1.5 1.5 0 0 0 3 4.5v8A1.5 1.5 0 0 0 4.5 14H7"/></svg>
        </button>}
      </div>
    </div>
    {editing && <label className="brief-editor-label">Brief Markdown<textarea className="brief-editor" value={draft} onChange={(event) => setDraft(event.target.value)} /></label>}
    {copyMessage && <p className="copy-status" role="status">{copyMessage}</p>}
    <p className="run-report-brief">{analysis.brief}</p>
    {(() => { const label = analysis.hiringOutlook?.label ?? 'Insufficient evidence'; const tone = label === 'Favourable' ? 'favourable' : label === 'Competitive' ? 'competitive' : label === 'Hard to fill' ? 'hard-to-fill' : 'insufficient'; return <section className={`run-outlook outlook-${tone}`} id={findingId('outlook', 0)} tabIndex={-1} aria-labelledby="hiring-outlook-title"><div className="outlook-heading"><h2 id="hiring-outlook-title">Hiring outlook</h2><span className="outlook-badge">{label}</span></div><p>{analysis.hiringOutlook?.reason ?? analysis.hiringDifficulty?.message ?? 'There is not enough comparable evidence to assess this market.'}</p>{outlookPatternSupport.length > 0 && <div className="outlook-pattern-chart"><h3>Patterns in outlook evidence</h3><ul aria-label="Hiring patterns documented in outlook evidence">{outlookPatternSupport.map(({ label: patternLabel, count }) => <li key={patternLabel}><span>{patternLabel}</span><span className="outlook-pattern-bar" aria-hidden="true"><span style={{ width: `${(count / outlookPostingCount) * 100}%` }} /></span><strong>{count} of {outlookPostingCount}</strong></li>)}</ul><p className="report-count">Postings cited in the outlook</p></div>}{analysis.hiringOutlook?.evidence && <EvidenceList evidence={analysis.hiringOutlook.evidence} postings={postings} openPosting={openPosting} target={findingId('outlook', 0)} label="Hiring outlook" onShowSources={onShowSources} />}</section>; })()}
    {analysis.consultantBrief && <section className="consultant-brief" aria-label="Consultant brief">
      {([
        ['Market read', analysis.consultantBrief.marketRead],
        ['Role positioning', analysis.consultantBrief.rolePositioning],
        ['Requirements', analysis.consultantBrief.requirements],
        ['Publication plan', analysis.consultantBrief.publicationPlan],
        ['Client decisions', analysis.consultantBrief.clientDecisions],
      ] as const).filter(([, content]) => content?.trim()).map(([heading, content]) => <section className="consultant-brief-section" key={heading}><h3>{heading}</h3><p>{content}</p></section>)}
    </section>}
    {!!analysis.reportDimensions?.workArrangements.length && <section className="run-report-group dimension-report"><h2>Work arrangements</h2>
      <ul className="dimension-chart" aria-label="Work arrangement mentions">
        {analysis.reportDimensions.workArrangements.map((item, index) => <li className="dimension-chart-row" id={findingId('arrangement', index)} tabIndex={-1} key={item.label}>
          <span className="dimension-label">{item.label}</span>
          {analysis.reviewedPostingCount ? <span className="dimension-bar" aria-hidden="true"><span style={{ width: `${(item.postingCount / analysis.reviewedPostingCount) * 100}%` }} /></span> : <span className="dimension-bar dimension-bar-empty" aria-hidden="true" />}
          <strong>{item.postingCount}{analysis.reviewedPostingCount ? ` of ${analysis.reviewedPostingCount}` : ''}</strong>
          <EvidenceList evidence={item.evidence} postings={postings} openPosting={openPosting} target={findingId('arrangement', index)} label={item.label} onShowSources={onShowSources} />
        </li>)}
      </ul>
    </section>}
    {!!analysis.reportDimensions?.qualifications.length && <section className="run-report-group dimension-report"><h2>Qualifications</h2>
      <ul className="qualification-chart" aria-label="Required and preferred qualification mentions">
        {analysis.reportDimensions.qualifications.map((item, index) => <li className="qualification-chart-row" key={item.label}>
          <h3>{item.label}</h3>
          {(['Required', 'Preferred'] as const).map((kind) => {
            const required = kind === 'Required';
            const count = required ? item.requiredPostingCount : item.preferredPostingCount;
            const evidence = required ? item.requiredEvidence : item.preferredEvidence;
            const target = findingId(required ? 'qualification-required' : 'qualification-preferred', index);
            return <div className="qualification-kind" id={target} tabIndex={-1} key={kind}>
              <span>{kind}</span>
              {analysis.reviewedPostingCount ? <span className="dimension-bar" aria-hidden="true"><span style={{ width: `${(count / analysis.reviewedPostingCount) * 100}%` }} /></span> : <span className="dimension-bar dimension-bar-empty" aria-hidden="true" />}
              <strong>{count}{analysis.reviewedPostingCount ? ` of ${analysis.reviewedPostingCount}` : ''}</strong>
              <EvidenceList evidence={evidence} postings={postings} openPosting={openPosting} target={target} label={`${kind.toLowerCase()} ${item.label}`} onShowSources={onShowSources} />
            </div>;
          })}
        </li>)}
      </ul>
    </section>}
    {analysis.skills.length > 0 && <section className="run-report-group skills-report"><h2>Skills in demand</h2>
      <div className={findingRowsClass}>{analysis.skills.map((item) => <FindingRow key={item.label} label={item.label} evidence={item.evidence} postings={postings} openPosting={openPosting} target={findingId('skill', item.label)} onShowSources={onShowSources} />)}</div>
    </section>}
    {analysis.hiringPatterns.length > 0 && <section className="run-report-group hiring-patterns-report"><h2>Hiring patterns</h2>
      <div className={`finding-rows${hideCitations ? ' is-uncited' : ''}`}>{analysis.hiringPatterns.map((item) => <FindingRow key={item.label} label={item.label} evidence={item.evidence} postings={postings} openPosting={openPosting} target={findingId('pattern', item.label)} onShowSources={onShowSources} />)}</div>
    </section>}
    {(analysis.consultantBrief?.compensation?.trim() || analysis.salary.groups.length > 0 || analysis.salary.status === 'insufficient') && <section className="run-report-group pay-report"><h2>Pay</h2>
      {analysis.salary.disclosure && <>
        <PayDisclosureChart disclosure={analysis.salary.disclosure} />
        <PayDisclosureQuotes analysis={analysis} postings={postings} openPosting={openPosting} onShowSources={onShowSources} />
      </>}
      {analysis.salary.groups.length === 0 && <p className="pay-guidance">
        {analysis.salary.disclosure ? 'There is no comparable advertised pay band. Confirm the approved base-pay range before publishing.' :
          analysis.consultantBrief?.compensation || 'Insufficient comparable pay evidence.'}
      </p>}
      {analysis.salary.groups.some((group) => group.lowerBoundDistribution && group.upperBoundDistribution) && <p className="pay-disclosure-line">The typical range uses the middle starting offer and the middle top offer across the ads.</p>}
      {analysis.salary.groups.length > 0 && <div className="pay-evidence-group">
      {analysis.salary.groups.map((group, index) => <article className="report-finding" id={findingId('pay', index)} tabIndex={-1} key={findingId('pay', index)}>
        <h4>{group.currency} per {group.period}</h4>
        <p className="report-count">Based on {group.postingCount} ads</p>
        <PayDistribution group={group} />
        <EvidenceList evidence={group.evidence} postings={postings} openPosting={openPosting} target={findingId('pay', index)} label={`Pay per ${group.period}`} onShowSources={onShowSources} />
      </article>)}
      </div>}
    </section>}
    {analysis.hiringDifficulty?.status === 'insufficient' && <p className="report-note">{analysis.hiringDifficulty.message}</p>}
    {analysis.recommendations && <section className="run-report-group"><h3>Recommendations</h3>
      {analysis.recommendations.titles.map((item, index) => renderFinding(item, findingId('title', index)))}
    </section>}
    {experienceRows.length > 0 && <section className="run-report-group dimension-report"><h2>Experience by role level</h2>
      <p className="report-count">Minimum years required in ads that stated a number. The dot is the median across those ads.</p>
      <ul className="experience-level-list">{experienceRows.map((item, index) => <li className="experience-level-row" id={findingId('experience', index)} tabIndex={-1} key={item.level}>
        <h3>{item.level}</h3><p><strong>{item.postingCount}</strong> {item.postingCount === 1 ? 'job ad' : 'job ads'}</p>
        <p>Median {item.medianYears} years · {item.minimumYears === item.maximumYears ? `${item.minimumYears} years stated` : `${item.minimumYears}–${item.maximumYears} years stated`}</p>
        <div className="pay-interval-track experience-range-track" aria-hidden="true">
          <span className="pay-interval-range" style={{ left: `${experiencePosition(item.minimumYears)}%`, width: `${experiencePosition(item.maximumYears - item.minimumYears)}%` }} />
          <span className="pay-interval-median" style={{ left: `${experiencePosition(item.medianYears)}%` }} />
        </div>
        <EvidenceList evidence={item.evidence} postings={postings} openPosting={openPosting} target={findingId('experience', index)} label={`Experience for ${item.level}`} onShowSources={onShowSources} />
      </li>)}</ul>
    </section>}
    {analysis.jobDescription !== undefined && <section className="run-report-group sample-job-description">
      <div className="run-report-heading"><h2>Sample job description</h2>
        <div className="run-report-actions">
          <button type="button" className="scout-secondary" aria-expanded={editingJobDescription} onClick={() => setEditingJobDescription((open) => !open)}>{editingJobDescription ? 'Done editing' : 'Edit job description'}</button>
          <button type="button" className="scout-secondary" disabled={!jobDescription.trim()} onClick={copyJobDescription}>Copy job description</button>
        </div>
      </div>
      {jobDescriptionMessage && <p className="copy-status" role="status">{jobDescriptionMessage}</p>}
      {editingJobDescription ? <label className="brief-editor-label">Job description<textarea className="brief-editor" value={jobDescription} onChange={(event) => updateJobDescription(event.target.value)} /></label> : <pre className="job-description-copy">{jobDescription}</pre>}
    </section>}
  </section>;
}

export default function RunDetail({ run, onAnswer, onMore, moreBusy = false, replaying = false }: { run: RunDetailData; onAnswer?: (answer: string | Record<string, string>) => Promise<void> | void; onMore?: () => void; moreBusy?: boolean; replaying?: boolean }) {
  const [selected, setSelected] = useState<{ id: string; quote?: string; findingId?: string } | null>(null);
  const [hideCitations, setHideCitations] = useState(false);
  const [gridOpen, setGridOpen] = useState(false);
  const [sourcePicker, setSourcePicker] = useState<{ postings: RunPosting[]; label: string } | null>(null);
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
  const visibleIdsRef = useRef(visibleIds);
  const capacityRef = useRef(1);
  const overflowReached = useRef(false);

  const syncVisibleIds = (next: Set<string>) => {
    visibleIdsRef.current = next;
    setVisibleIds(next);
  };
  const addVisibleIds = (ids: string[]) => {
    if (!ids.length) return;
    const next = new Set(visibleIdsRef.current);
    ids.forEach((id) => next.add(id));
    syncVisibleIds(next);
  };
  const revealAllPending = () => {
    if (revealTimer.current !== undefined) window.clearTimeout(revealTimer.current);
    revealTimer.current = undefined;
    addVisibleIds(pendingIds.current.splice(0));
  };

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
      const hydratedIds = new Set(run.postings.map(({ id }) => id));
      syncVisibleIds(hydratedIds);
      overflowReached.current = hydratedIds.size >= capacityRef.current;
      return;
    }
    if (!additions.length) return;
    additions.forEach(({ id }) => knownIds.current.add(id));
    pendingIds.current.push(...additions.map(({ id }) => id).reverse());
    if (overflowReached.current || visibleIdsRef.current.size >= capacityRef.current) {
      overflowReached.current = true;
      revealAllPending();
      return;
    }
    const revealNext = () => {
      const id = pendingIds.current.shift();
      if (!id) { revealTimer.current = undefined; return; }
      addVisibleIds([id]);
      if (visibleIdsRef.current.size >= capacityRef.current) {
        overflowReached.current = true;
        revealAllPending();
        return;
      }
      revealTimer.current = window.setTimeout(revealNext, 1000);
    };
    if (revealTimer.current === undefined) revealNext();
  }, [run.postings, replaying]);

  useEffect(() => () => { if (revealTimer.current !== undefined) window.clearTimeout(revealTimer.current); }, []);

  const visiblePostings = run.postings.filter(({ id }) => visibleIds.has(id));
  const cardWidth = 288;
  const gap = 12;
  const columns = queueWidth ? Math.max(1, Math.floor((queueWidth + gap) / (cardWidth + gap))) : 1;
  const capacity = columns * 2;

  useLayoutEffect(() => {
    capacityRef.current = capacity;
    if (visibleIdsRef.current.size >= capacity) {
      overflowReached.current = true;
      revealAllPending();
    }
  }, [capacity]);
  const shownCount = visiblePostings.length > capacity ? capacity - 1 : visiblePostings.length;
  const queuePostings = visiblePostings.slice(0, shownCount);
  const overflowCount = visiblePostings.length - queuePostings.length;
  const highlights = postingHighlights(!hideCitations && run.status === 'completed' ? run.analysis : null);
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
      <a className="run-back-link" href="/"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m12.5 4.5-5.5 5.5 5.5 5.5" /></svg>Home</a>
    </header>

    <div className="run-detail-grid">
      <section className="run-brief" aria-labelledby="run-title">
        <h1 id="run-title">{run.title}</h1>
        {progressLabel && <p className="run-progress-status" role="status"><span className="analysis-loader" aria-hidden="true" />{progressLabel}</p>}
        {clarification && <button className="broaden-action" type="button" onClick={() => clarificationDialog.current?.showModal()}>Answer questions</button>}
        <p className="run-brief-summary">{run.description}</p>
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
      {run.postings.length ? <div className="posting-queue" ref={queueRef} aria-label="Matching job postings" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
        {queuePostings.map((posting) => <article className="posting-queue-card" id={`posting-${encodeURIComponent(posting.id)}`} key={posting.id}>
          <span className="posting-card-topline">{posting.source ?? 'Employer posting'}</span>
          <span className="posting-card-title">{renderHighlights(posting.title, highlightRanges(posting.title, posting.id, highlights))}</span>
          <PostingPreview posting={posting} highlights={highlights} />
          <button type="button" className="posting-card-employer" onClick={() => setSelected({ id: posting.id })} aria-haspopup="dialog" aria-label={`Open ${posting.title} at ${posting.employer}`}><EmployerMark posting={posting} /><span className="posting-card-employer-copy">{posting.employer}<small title={posting.location ?? undefined}>{posting.location}</small></span><svg className="posting-card-arrow" viewBox="0 0 20 20" aria-hidden="true"><path d="m7.5 4.5 5.5 5.5-5.5 5.5" /></svg></button>
        </article>)}
        {overflowCount > 0 && <button className="posting-queue-more" type="button" onClick={() => { setSelected(null); setGridOpen(true); }} aria-label={`Open all ${run.postings.length} matching roles`}>+{overflowCount}</button>}
      </div> : <p className="run-postings-empty">Postings will appear here as they’re found.</p>}
      {run.skills.length > 0 && <ul className="skill-badges" aria-label="Observed skills">{run.skills.map((skill) => <SkillBadge key={skill.key} skill={skill} />)}</ul>}
      {run.status === 'completed' && run.hasMore && onMore && <button className="broaden-action" type="button" disabled={moreBusy} onClick={onMore}>{moreBusy ? 'Looking for more…' : 'Load more postings'}</button>}
    </section>
    {run.analysis && <AnalysisReport analysis={run.analysis} postings={run.postings} openPosting={hideCitations ? undefined : (id, quote, target) => setSelected({ id, quote, findingId: target })} hideCitations={hideCitations} toggleCitations={() => setHideCitations((value) => !value)} onShowSources={(sources, label) => { setSelected(null); setSourcePicker({ postings: sources, label }); setGridOpen(true); }} />}
    <PostingDialog postings={sourcePicker?.postings ?? run.postings} selectedId={selected?.id ?? null} selectedQuote={selected?.quote} selectedFinding={selected?.findingId} grid={gridOpen} gridTitle={sourcePicker ? `Sources for ${sourcePicker.label}` : 'Matching roles'} highlights={highlights} onClose={() => { setSelected(null); setGridOpen(false); setSourcePicker(null); }} onOpenPosting={(id) => { setGridOpen(false); setSelected({ id }); }} />
  </main>;
}
