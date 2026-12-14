import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { AnnualPayObservation, MarketAnalysis } from '../services/sse.service';
import AnnualPayChart from './AnnualPayChart';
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
  phase: 'planning' | 'searching' | 'analysing' | 'summarizing' | 'paused' | 'completed' | 'failed' | 'interrupted' | 'awaiting_answer';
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
  analysis.salary.groups.forEach((group, index) => addEvidence(group.evidence, findingId('pay', index)));
  if (analysis.salary.disclosure) addEvidence(analysis.salary.disclosure.evidence, findingId('disclosure', 0));
  if (analysis.hiringOutlook?.evidence) addEvidence(analysis.hiringOutlook.evidence, findingId('outlook', 0));
  analysis.reportDimensions?.experienceDistribution?.groups.forEach((group) => addEvidence(group.evidence, findingId('experience', group.minimumYears)));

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
    const mark = <mark className={`posting-evidence-mark${span.findingId.startsWith('brief-experience-') ? ' experience-evidence-mark' : ''}`} key={span.start}>{phrase}</mark>;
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
  return <span className="posting-card-preview is-clamped">{renderHighlights(text, highlightRanges(text, posting.id, highlights))}</span>;
}

function SourceCitation({ posting, onOpen }: { posting: RunPosting; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  return <button className="source-citation" type="button" title={posting.employer} onClick={onOpen} aria-haspopup="dialog" aria-label={`Open source posting: ${posting.title} at ${posting.employer}`}>
    {posting.logoUrl && !failed && <img src={posting.logoUrl} alt="" onError={() => setFailed(true)} />}
    <span>{posting.employer}</span>
  </button>;
}

function ClipboardIcon() {
  return <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="7" y="7" width="9" height="10" rx="1.5"/><path d="M13 7V4.5A1.5 1.5 0 0 0 11.5 3h-7A1.5 1.5 0 0 0 3 4.5v8A1.5 1.5 0 0 0 4.5 14H7"/></svg>;
}

function CopyFeedbackIcon({ failed }: { failed: boolean }) {
  return <svg viewBox="0 0 20 20" aria-hidden="true"><path d={failed ? 'm6 6 8 8m0-8-8 8' : 'm4.5 10 3.5 3.5 7.5-7.5'} /></svg>;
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
    <h3>{label}</h3>
    {matched.length > 0 && <CitationList matched={matched} evidence={evidence} openPosting={openPosting} target={target} label={label} onShowSources={onShowSources} className="finding-row-sources" />}
  </article>;
}

function ExperienceDistribution({ distribution, postings, openPosting, onShowSources }: { distribution: NonNullable<NonNullable<MarketAnalysis['reportDimensions']>['experienceDistribution']>; postings: RunPosting[]; openPosting?: OpenPosting; onShowSources: (sources: RunPosting[], label: string, evidence?: Evidence[], target?: string) => void }) {
  const maxCount = Math.max(...distribution.groups.map(({ postingCount }) => postingCount), 1);
  const median = distribution.medianMinimumYears;
  return <section className="run-report-group experience-report" aria-labelledby="experience-title">
    <h2 id="experience-title">Experience brief</h2>
    <p className="experience-summary">{distribution.postingCount} of {distribution.reviewedPostingCount} reviewed ads state a minimum experience requirement{median !== null ? ` · median ${median} years` : ''}</p>
    <div className="experience-bars" role="list" aria-label="Postings by advertised minimum years of experience">
      {distribution.groups.map((group) => {
        const target = findingId('experience', group.minimumYears);
        const label = `${group.minimumYears} ${group.minimumYears === 1 ? 'year' : 'years'} minimum`;
        const width = `${(group.postingCount / maxCount) * 100}%`;
        const sourceIds = new Set(group.evidence.map(({ jobId }) => jobId));
        const matched = postings.filter(({ id }) => sourceIds.has(id));
        return <div className="experience-bar-row" role="listitem" key={group.minimumYears} id={target} tabIndex={-1}>
          <span className="experience-bar-label">{label}</span>
          <button type="button" className="experience-bar-track" aria-label={`${label}: ${group.postingCount} postings`} disabled={!openPosting || !matched.length} onClick={() => {
            if (matched.length === 1) {
              const evidence = group.evidence.find(({ jobId }) => jobId === matched[0].id);
              if (evidence) openPosting?.(evidence.jobId, evidence.quote, target);
            } else if (matched.length > 1) onShowSources(matched, label, group.evidence, target);
          }}><span className="experience-bar-fill" style={{ width }} /></button>
          <span className="experience-bar-count" aria-hidden="true">{group.postingCount}</span>
        </div>;
      })}
    </div>
  </section>;
}

function AnalysisReport({ analysis, postings, openPosting, hideCitations, toggleCitations, onShowSources }: { analysis: MarketAnalysis; postings: RunPosting[]; openPosting?: OpenPosting; hideCitations: boolean; toggleCitations: () => void; onShowSources: (sources: RunPosting[], label: string, evidence?: Evidence[], target?: string) => void }) {
  type CopyOutcome = 'success' | 'failure';
  type DocsOutcome = 'opened-copied' | 'opened-copy-failed' | 'blocked-copied' | 'blocked-copy-failed';
  const [copyOutcome, setCopyOutcome] = useState<CopyOutcome | null>(null);
  const [jobDescriptionCopyOutcome, setJobDescriptionCopyOutcome] = useState<CopyOutcome | null>(null);
  const [docsOutcome, setDocsOutcome] = useState<DocsOutcome | null>(null);
  const reportRef = useRef<HTMLElement>(null);
  const previousFindingPositions = useRef(new Map<string, DOMRect>());
  const findingTransitions = useRef(new Map<HTMLElement, Animation>());
  const findingRowsClass = `finding-rows${hideCitations ? ' is-uncited' : ''}`;
  const toggleReportCitations = () => {
    const rows = reportRef.current?.querySelectorAll<HTMLElement>('.skills-report .report-finding-row') ?? [];
    previousFindingPositions.current = new Map(Array.from(rows, (row) => [row.id, row.getBoundingClientRect()]));
    toggleCitations();
  };
  useLayoutEffect(() => {
    const report = reportRef.current;
    if (!report) return;
    for (const transition of findingTransitions.current.values()) transition.cancel();
    findingTransitions.current.clear();
    const items = Array.from(report.querySelectorAll<HTMLElement>('.skills-report .report-finding-row'));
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
  const copyMarkdown = async () => {
    if (!analysis.markdown) return;
    setCopyOutcome(null);
    try { await navigator.clipboard.writeText(analysis.markdown); setCopyOutcome('success'); }
    catch { setCopyOutcome('failure'); }
  };
  const copyJobDescription = async () => {
    if (!analysis.jobDescription) return;
    setDocsOutcome(null);
    try { await navigator.clipboard.writeText(analysis.jobDescription); setJobDescriptionCopyOutcome('success'); }
    catch { setJobDescriptionCopyOutcome('failure'); }
  };
  const openJobDescriptionInDocs = async () => {
    setJobDescriptionCopyOutcome(null);
    const docsTab = window.open('https://docs.new', '_blank');
    if (docsTab) docsTab.opener = null;
    try {
      await navigator.clipboard.writeText(analysis.jobDescription ?? '');
      setDocsOutcome(docsTab ? 'opened-copied' : 'blocked-copied');
    } catch {
      setDocsOutcome(docsTab ? 'opened-copy-failed' : 'blocked-copy-failed');
    }
  };
  return <section ref={reportRef} className="run-report" aria-labelledby="run-report-title">
    <div className="run-report-heading">
      <h2 id="run-report-title">Market brief</h2>
      <div className="run-report-actions">
        <label className="citation-switch">
          <input type="checkbox" role="switch" checked={!hideCitations} onChange={toggleReportCitations} />
          <span className="citation-switch-track" aria-hidden="true" />
          <span>Show citations</span>
        </label>
        {analysis.markdown && <button className="markdown-copy" type="button" onClick={copyMarkdown} aria-label="Copy report as Markdown" title="Copy report as Markdown">
          {copyOutcome ? <CopyFeedbackIcon failed={copyOutcome === 'failure'} /> : <ClipboardIcon />}
        </button>}
      </div>
    </div>
    {copyOutcome && <span className="visually-hidden" role="status">{copyOutcome === 'success' ? 'Report copied.' : 'Could not copy report.'}</span>}
    <p className="run-report-brief">{analysis.brief}</p>
    {analysis.report?.exploredPostingCount != null && <p className="run-market-perspective">{analysis.report.exploredPostingCount} unique ads explored</p>}
    {analysis.marketPerspective?.trim() && <p className="run-market-perspective">{analysis.marketPerspective}</p>}
    {analysis.observedDemand && <section className="run-report-group observed-demand" aria-labelledby="observed-demand-title">
      <h2 id="observed-demand-title">Observed demand</h2>
      {(() => {
        const demand = analysis.observedDemand;
        const leaders = demand.topEmployers ?? [];
        const highest = Math.max(0, ...leaders.map(({ postingCount }) => postingCount));
        const top = highest > 0 ? leaders.filter(({ postingCount }) => postingCount === highest) : [];
        const oneEach = leaders.length > 0 && leaders.every(({ postingCount }) => postingCount === 1);
        const dateLabel = (raw?: string) => {
          if (!raw) return null;
          const date = new Date(/^\d{4}-\d{2}-\d{2}$/.test(raw) ? `${raw}T00:00:00Z` : raw);
          return Number.isNaN(date.valueOf()) ? null : date.toLocaleDateString(undefined, { dateStyle: 'medium', timeZone: 'UTC' });
        };
        const earliestLabel = dateLabel(demand.earliestPostedAt);
        const latestLabel = dateLabel(demand.latestPostedAt);
        return <>
          {oneEach && <p className="demand-leaders">One posting per named employer</p>}
          {!oneEach && top.length > 0 && <p className="demand-leaders"><strong>{top.map(({ name }) => name).join(', ')}</strong>{top.length === 1 ? ' led' : ' tied'} with {highest} {highest === 1 ? 'posting' : 'postings'}</p>}
          {(earliestLabel || latestLabel || demand.unknownDateCount != null) && <p className="demand-recency">{earliestLabel && latestLabel ? `Posted ${earliestLabel}–${latestLabel}` : latestLabel ? `Latest posted ${latestLabel}` : earliestLabel ? `Earliest posted ${earliestLabel}` : ''}{demand.unknownDateCount != null ? `${earliestLabel || latestLabel ? ' · ' : ''}${demand.unknownDateCount} undated` : ''}</p>}
        </>;
      })()}
    </section>}
    {(() => { const label = analysis.hiringOutlook?.label; const tone = label === 'Favourable' ? 'favourable' : label === 'Competitive' ? 'competitive' : label === 'Hard to fill' ? 'hard-to-fill' : 'insufficient'; return <section className={`run-outlook outlook-${tone}`} id={findingId('outlook', 0)} tabIndex={-1} aria-labelledby="hiring-outlook-title"><div className="outlook-heading"><h2 id="hiring-outlook-title">Hiring outlook</h2>{label && <span className="outlook-badge">{label}</span>}</div><p>{analysis.hiringOutlook?.reason ?? analysis.hiringDifficulty?.message ?? 'There is not enough comparable evidence to assess this market.'}</p>{analysis.hiringOutlook?.evidence && <EvidenceList evidence={analysis.hiringOutlook.evidence} postings={postings} openPosting={openPosting} target={findingId('outlook', 0)} label="Hiring outlook" onShowSources={onShowSources} />}</section>; })()}
    {analysis.consultantBrief && <section className="consultant-brief" aria-label="Consultant brief">
      {([
        ['Market read', analysis.consultantBrief.marketRead],
        ['Role positioning', analysis.consultantBrief.rolePositioning],
        ['Requirements', analysis.consultantBrief.requirements],
        ['Publication plan', analysis.consultantBrief.publicationPlan],
        ['Client decisions', analysis.consultantBrief.clientDecisions],
      ] as const).filter(([, content]) => content?.trim()).map(([heading, content]) => <section className="consultant-brief-section" key={heading}><h3>{heading}</h3><p>{content}</p></section>)}
    </section>}
    {analysis.skills.length > 0 && <section className="run-report-group skills-report"><h2>Skills in demand</h2>
      <div className={findingRowsClass}>{analysis.skills.map((item) => <FindingRow key={item.label} label={item.label} evidence={item.evidence} postings={postings} openPosting={openPosting} target={findingId('skill', item.label)} onShowSources={onShowSources} />)}</div>
    </section>}
    {analysis.reportDimensions?.experienceDistribution && <ExperienceDistribution distribution={analysis.reportDimensions.experienceDistribution} postings={postings} openPosting={openPosting} onShowSources={onShowSources} />}
    {(analysis.consultantBrief?.compensation?.trim() || analysis.salary.groups.length > 0 || analysis.salary.status === 'insufficient' || (analysis.salary.annualObservations?.length ?? 0) > 0) && (() => {
      const annualObservations = analysis.salary.annualObservations ?? [];
      const annualDisclosedCount = new Set(annualObservations.map(({ jobId }) => jobId)).size;
      const disclosedCount = analysis.salary.disclosure?.disclosedPostingCount ?? annualDisclosedCount;
      const reviewedCount = analysis.salary.disclosure?.reviewedPostingCount ?? analysis.reviewedPostingCount ?? postings.length;
      const byCurrency = new Map<string, AnnualPayObservation[]>();
      annualObservations.forEach((observation) => byCurrency.set(observation.currency, [...(byCurrency.get(observation.currency) ?? []), observation]));
      const annualGroups = analysis.salary.groups.filter((group) => /^(year|yearly|annual|annually)$/i.test(group.period.trim()));
      const requestedGroups = analysis.requestedCurrency
        ? annualGroups.filter((group) => group.currency.toUpperCase() === analysis.requestedCurrency!.toUpperCase())
        : annualGroups;
      const missingRequestedGroup = Boolean(analysis.requestedCurrency && !requestedGroups.length && annualGroups.some((group) => group.currency.toUpperCase() !== analysis.requestedCurrency!.toUpperCase()));
      const disclosureRate = analysis.salary.disclosure?.rate ?? (reviewedCount > 0 ? disclosedCount / reviewedCount : null);
      const disclosureText = `${disclosureRate == null ? '' : `${new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 0 }).format(disclosureRate)} · `}${disclosedCount} of ${reviewedCount} postings disclosed pay`;
      const money = (currency: string, value: number) => {
        const locale = currency.toUpperCase() === 'INR' ? 'en-IN' : undefined;
        try { return new Intl.NumberFormat(locale, { style: 'currency', currency, maximumFractionDigits: 0 }).format(value); }
        catch { return `${currency} ${new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(value)}`; }
      };
      return <section className="run-report-group pay-report"><h2>Pay</h2>
        {reviewedCount > 0 && <p id={findingId('disclosure', 0)} className="pay-disclosure-line">{disclosureText}</p>}
        {missingRequestedGroup && <p className="pay-guidance">No comparable annual pay in {analysis.requestedCurrency}</p>}
        {analysis.consultantBrief?.compensation?.trim() && annualObservations.length > 0 && !missingRequestedGroup && <p className="pay-guidance">{analysis.consultantBrief.compensation}</p>}
        {requestedGroups.map((group, index) => {
          const distributions = [
            ['Lower ends', group.lowerBoundDistribution],
            ['Upper ends', group.upperBoundDistribution],
          ] as const;
          const available = distributions.filter(([, distribution]) => distribution);
          if (!available.length) return null;
          return <div className="pay-distribution" key={`${group.currency}-${group.period}-${index}`}>
            <h3>{group.currency} · {group.period}</h3>
            {available.map(([label, distribution]) => <p key={label}><strong>{label}:</strong> median {money(group.currency, distribution!.median)} · middle 50% {money(group.currency, distribution!.q1)}–{money(group.currency, distribution!.q3)}</p>)}
          </div>;
        })}
        {[...byCurrency].map(([currency, observations]) => <AnnualPayChart key={currency} currency={currency} observations={observations} postings={postings} openPosting={openPosting} />)}
        {annualObservations.length === 0 && <p className="pay-guidance">{analysis.consultantBrief?.compensation || 'No annual pay amounts were available to plot.'}</p>}
      </section>;
    })()}
    {analysis.jobDescription !== undefined && <section className="run-report-group sample-job-description">
      <div className="run-report-heading"><h2>Sample job description</h2>
        <div className="run-report-actions">
          <button type="button" className="markdown-copy" disabled={!analysis.jobDescription?.trim()} onClick={copyJobDescription} aria-label="Copy job description" title="Copy job description">{jobDescriptionCopyOutcome ? <CopyFeedbackIcon failed={jobDescriptionCopyOutcome === 'failure'} /> : <ClipboardIcon />}</button>
          <button type="button" className="scout-secondary docs-action" disabled={!analysis.jobDescription?.trim()} onClick={openJobDescriptionInDocs} aria-label="Open in Google Docs"><span>Open in Google Docs</span>{docsOutcome && <small>{docsOutcome === 'opened-copied' ? 'Docs opened · copied' : docsOutcome === 'opened-copy-failed' ? 'Docs opened · copy failed' : docsOutcome === 'blocked-copied' ? 'Copied · Docs blocked' : 'Copy failed'}</small>}</button>
        </div>
      </div>
      {jobDescriptionCopyOutcome && <span className="visually-hidden" role="status">{jobDescriptionCopyOutcome === 'success' ? 'Job description copied.' : 'Could not copy job description.'}</span>}
      {docsOutcome && <span className="visually-hidden" role="status">{docsOutcome === 'opened-copied' ? 'Google Docs opened. Job description copied.' : docsOutcome === 'opened-copy-failed' ? 'Google Docs opened, but copying the job description failed.' : docsOutcome === 'blocked-copied' ? 'Job description copied, but Google Docs could not open.' : 'Could not open Google Docs or copy the job description.'}</span>}
      <pre className="job-description-copy">{analysis.jobDescription}</pre>
    </section>}
  </section>;
}

export default function RunDetail({ run, onAnswer, onStop, onResume, replaying = false }: { run: RunDetailData; onAnswer?: (answer: string | Record<string, string>) => Promise<void> | void; onStop?: (action: 'finish' | 'pause') => Promise<void> | void; onResume?: () => Promise<void> | void; replaying?: boolean }) {
  const { postings } = run;
  const [selected, setSelected] = useState<{ id: string; quote?: string; findingId?: string } | null>(null);
  const [hideCitations, setHideCitations] = useState(false);
  const [gridOpen, setGridOpen] = useState(false);
  const [sourcePicker, setSourcePicker] = useState<{ postings: RunPosting[]; label: string; evidence?: Evidence[]; target?: string } | null>(null);
  const [answer, setAnswer] = useState('');
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [answering, setAnswering] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [stopError, setStopError] = useState('');
  const clarificationDialog = useRef<HTMLDialogElement>(null);
  const stopDialog = useRef<HTMLDialogElement>(null);
  const workspaceRef = useRef<HTMLElement>(null);
  const queueRef = useRef<HTMLDivElement>(null);
  const queuePositions = useRef(new Map<string, number>());
  const [queueWidth, setQueueWidth] = useState(0);
  const [visibleIds, setVisibleIds] = useState<Set<string>>(() => new Set(run.postings.map(({ id }) => id)));
  const [arrivingIds, setArrivingIds] = useState<Set<string>>(() => new Set());
  const knownIds = useRef(new Set(run.postings.map(({ id }) => id)));
  const pendingIds = useRef<string[]>([]);
  const revealTimer = useRef<number | undefined>(undefined);
  const visibleIdsRef = useRef(visibleIds);
  const capacityRef = useRef(0);
  const overflowReached = useRef(false);
  const [visibleSkillKeys, setVisibleSkillKeys] = useState<Set<string>>(() => new Set(run.skills.map(({ key }) => key)));
  const [arrivingSkillKeys, setArrivingSkillKeys] = useState<Set<string>>(() => new Set());
  const visibleSkillKeysRef = useRef(visibleSkillKeys);
  const knownSkillKeys = useRef(new Set(run.skills.map(({ key }) => key)));
  const pendingSkillKeys = useRef<string[]>([]);
  const skillRevealTimer = useRef<number | undefined>(undefined);

  useLayoutEffect(() => {
    const currentIds = new Set(postings.map(({ id }) => id));
    pendingIds.current = pendingIds.current.filter((id) => currentIds.has(id));
    const activeVisibleIds = new Set([...visibleIdsRef.current].filter((id) => currentIds.has(id)));
    if (activeVisibleIds.size !== visibleIdsRef.current.size) syncVisibleIds(activeVisibleIds);
    overflowReached.current = capacityRef.current > 0 && activeVisibleIds.size >= capacityRef.current;
  }, [postings]);

  useEffect(() => {
    if (selected && !postings.some(({ id }) => id === selected.id)) {
      setSelected(null);
      setGridOpen(false);
      setSourcePicker(null);
    } else if (gridOpen && !(sourcePicker?.postings ?? postings).length) {
      setGridOpen(false);
      setSourcePicker(null);
    }
  }, [postings, selected, gridOpen, sourcePicker]);

  const motionInterval = () => {
    if (!workspaceRef.current || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return 0;
    return Number.parseFloat(getComputedStyle(workspaceRef.current).getPropertyValue('--queue-motion-ms')) || 0;
  };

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
    const additions = postings.filter(({ id }) => !knownIds.current.has(id));
    if (replaying) {
      if (revealTimer.current !== undefined) window.clearTimeout(revealTimer.current);
      revealTimer.current = undefined;
      pendingIds.current = [];
      postings.forEach(({ id }) => knownIds.current.add(id));
      const hydratedIds = new Set(postings.map(({ id }) => id));
      syncVisibleIds(hydratedIds);
      overflowReached.current = capacityRef.current > 0 && hydratedIds.size >= capacityRef.current;
      return;
    }
    if (!additions.length) return;
    additions.forEach(({ id }) => knownIds.current.add(id));
    setArrivingIds((current) => new Set([...current, ...additions.map(({ id }) => id)]));
    pendingIds.current.push(...additions.map(({ id }) => id).reverse());
    if (overflowReached.current || (capacityRef.current > 0 && visibleIdsRef.current.size >= capacityRef.current)) {
      overflowReached.current = true;
      revealAllPending();
      return;
    }
    const revealNext = () => {
      const id = pendingIds.current.shift();
      if (!id) { revealTimer.current = undefined; return; }
      addVisibleIds([id]);
      if (capacityRef.current > 0 && visibleIdsRef.current.size >= capacityRef.current) {
        overflowReached.current = true;
        revealAllPending();
        return;
      }
      revealTimer.current = window.setTimeout(revealNext, motionInterval());
    };
    if (revealTimer.current === undefined) revealNext();
  }, [postings, replaying]);

  useEffect(() => () => { if (revealTimer.current !== undefined) window.clearTimeout(revealTimer.current); }, []);

  useEffect(() => {
    const additions = run.skills.filter(({ key }) => !knownSkillKeys.current.has(key));
    if (replaying) {
      if (skillRevealTimer.current !== undefined) window.clearTimeout(skillRevealTimer.current);
      skillRevealTimer.current = undefined;
      pendingSkillKeys.current = [];
      run.skills.forEach(({ key }) => knownSkillKeys.current.add(key));
      const hydratedKeys = new Set(run.skills.map(({ key }) => key));
      visibleSkillKeysRef.current = hydratedKeys;
      setVisibleSkillKeys(hydratedKeys);
      return;
    }
    if (!additions.length) return;
    additions.forEach(({ key }) => knownSkillKeys.current.add(key));
    setArrivingSkillKeys((current) => new Set([...current, ...additions.map(({ key }) => key)]));
    pendingSkillKeys.current.push(...additions.map(({ key }) => key));
    const revealNext = () => {
      const key = pendingSkillKeys.current.shift();
      if (!key) { skillRevealTimer.current = undefined; return; }
      const next = new Set(visibleSkillKeysRef.current);
      next.add(key);
      visibleSkillKeysRef.current = next;
      setVisibleSkillKeys(next);
      skillRevealTimer.current = window.setTimeout(revealNext, motionInterval());
    };
    if (skillRevealTimer.current === undefined) revealNext();
  }, [run.skills, replaying]);

  useEffect(() => () => { if (skillRevealTimer.current !== undefined) window.clearTimeout(skillRevealTimer.current); }, []);

  const visiblePostings = postings.filter(({ id }) => visibleIds.has(id));
  const visibleSkills = run.skills.filter(({ key }) => visibleSkillKeys.has(key))
    .map((skill, index) => ({ skill, index }))
    .sort((left, right) => right.skill.postingCount - left.skill.postingCount || left.index - right.index)
    .map(({ skill }) => skill);
  const cardWidth = 288;
  const gap = 12;
  const columns = queueWidth ? Math.max(1, Math.floor((queueWidth + gap) / (cardWidth + gap))) : 1;
  const capacity = columns * 2;
  const measuredCapacity = queueWidth ? capacity : 0;

  useLayoutEffect(() => {
    capacityRef.current = measuredCapacity;
    if (capacityRef.current > 0 && visibleIdsRef.current.size >= capacity) {
      overflowReached.current = true;
      revealAllPending();
    }
  }, [measuredCapacity]);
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
    paused: 'Search paused',
  } as Partial<Record<RunActivity['phase'], string>>)[run.status];
  const canStop = ['planning', 'searching', 'analysing', 'paused'].includes(run.status);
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

  return <main ref={workspaceRef} className="run-workspace">
    <header className="run-topline">
      <a className="run-back-link" href="/"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m12.5 4.5-5.5 5.5 5.5 5.5" /></svg>Home</a>
    </header>

    <div className="run-detail-grid">
      <section className="run-brief" aria-labelledby="run-title">
        <h1 id="run-title">{run.title}</h1>
        {progressLabel && <div className="run-progress-row"><p className="run-progress-status" role="status">{run.status !== 'paused' && <span className="analysis-loader" aria-hidden="true" />}{progressLabel}</p>{canStop && onStop && <button className="run-stop-button" type="button" aria-label={run.status === 'paused' ? 'Search actions' : 'Stop search'} title={run.status === 'paused' ? 'Search actions' : 'Stop search'} onClick={() => stopDialog.current?.showModal()}><svg viewBox="0 0 20 20" aria-hidden="true"><rect x="5" y="5" width="10" height="10" rx="1.5" /></svg></button>}{run.status === 'paused' && onResume && <button className="run-resume-button" type="button" disabled={resuming || stopping} onClick={async () => { setResuming(true); setStopError(''); try { await onResume(); } catch (error) { setStopError(error instanceof Error ? error.message : 'The search could not be resumed. Try again.'); } finally { setResuming(false); } }}>{resuming ? 'Resuming…' : 'Resume'}</button>}</div>}
        {stopError && <p className="run-inline-message run-inline-error" role="alert">{stopError}</p>}
        <dialog ref={stopDialog} className="run-stop-dialog" aria-labelledby="run-stop-title" onClick={(event) => { if (event.target === stopDialog.current) stopDialog.current?.close(); }}>
          <h2 id="run-stop-title">{run.status === 'paused' ? 'Search paused' : 'Stop search'}</h2>
          {stopError && <p className="run-inline-message run-inline-error" role="alert">{stopError}</p>}
          {run.status === 'paused' && onResume && <button type="button" disabled={resuming || stopping} onClick={async () => { setResuming(true); setStopError(''); try { await onResume(); stopDialog.current?.close(); } catch (error) { setStopError(error instanceof Error ? error.message : 'The search could not be resumed. Try again.'); } finally { setResuming(false); } }}>{resuming ? 'Resuming…' : 'Resume'}</button>}
          {onStop && run.status !== 'paused' && <button type="button" disabled={stopping || resuming} onClick={async () => { setStopping(true); setStopError(''); try { await onStop('pause'); stopDialog.current?.close(); } catch (error) { setStopError(error instanceof Error ? error.message : 'The search could not be paused. Try again.'); } finally { setStopping(false); } }}>{stopping ? 'Pausing…' : 'Pause now'}</button>}
          {onStop && <button type="button" disabled={stopping || resuming} onClick={async () => { setStopping(true); setStopError(''); try { await onStop('finish'); stopDialog.current?.close(); } catch (error) { setStopError(error instanceof Error ? error.message : 'The brief could not be finished. Try again.'); } finally { setStopping(false); } }}>{stopping ? 'Finishing…' : 'Finish brief'}</button>}
          <button type="button" className="run-stop-dismiss" disabled={stopping || resuming} onClick={() => stopDialog.current?.close()}>Cancel</button>
        </dialog>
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
      {postings.length ? <div className="posting-queue" ref={queueRef} aria-label="Matching job postings" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
        {queuePostings.map((posting) => <article className={`posting-queue-card${arrivingIds.has(posting.id) ? ' is-arriving' : ''}`} id={`posting-${encodeURIComponent(posting.id)}`} key={posting.id}>
          <span className="posting-card-topline">{posting.source ?? 'Employer posting'}</span>
          <span className="posting-card-title">{renderHighlights(posting.title, highlightRanges(posting.title, posting.id, highlights))}</span>
          <PostingPreview posting={posting} highlights={highlights} />
          <button type="button" className="posting-card-employer" onClick={() => setSelected({ id: posting.id })} aria-haspopup="dialog" aria-label={`Open ${posting.title} at ${posting.employer}`}><EmployerMark posting={posting} /><span className="posting-card-employer-copy">{posting.employer}<small title={posting.location ?? undefined}>{posting.location}</small></span><svg className="posting-card-arrow" viewBox="0 0 20 20" aria-hidden="true"><path d="m7.5 4.5 5.5 5.5-5.5 5.5" /></svg></button>
        </article>)}
        {overflowCount > 0 && <button className="posting-queue-more" type="button" onClick={() => { setSelected(null); setGridOpen(true); }} aria-label={`Open all ${postings.length} matching roles`}>+{overflowCount}</button>}
      </div> : replaying ? <p className="run-postings-empty run-postings-loading" role="status"><span className="analysis-loader" aria-hidden="true" />Loading saved postings…</p> : run.status === 'completed' ? <p className="run-postings-empty">No matching postings</p> : null}
      {visibleSkills.length > 0 && <ul className="skill-badges" aria-label="Observed skills">
        {visibleSkills.map((skill) => <li className={`skill-badge${arrivingSkillKeys.has(skill.key) ? ' is-arriving' : ''}`} key={skill.key}>
          {skill.postingCount > 1 && <strong>{skill.postingCount}</strong>}<span>{skill.label}</span>
        </li>)}
      </ul>}
    </section>
    {run.analysis && <AnalysisReport analysis={run.analysis} postings={postings} openPosting={hideCitations ? undefined : (id, quote, target) => setSelected({ id, quote, findingId: target })} hideCitations={hideCitations} toggleCitations={() => setHideCitations((value) => !value)} onShowSources={(sources, label, evidence, target) => { setSelected(null); setSourcePicker({ postings: sources, label, evidence, target }); setGridOpen(true); }} />}
    <PostingDialog postings={sourcePicker?.postings ?? postings} selectedId={selected?.id ?? null} selectedQuote={selected?.quote} selectedFinding={selected?.findingId} grid={gridOpen} gridTitle={sourcePicker ? `Sources for ${sourcePicker.label}` : 'Matching roles'} highlights={highlights} onClose={() => { setSelected(null); setGridOpen(false); setSourcePicker(null); }} onOpenPosting={(id) => { setGridOpen(false); setSelected({ id, quote: sourcePicker?.evidence?.find((item) => item.jobId === id)?.quote, findingId: sourcePicker?.target }); }} />
  </main>;
}
