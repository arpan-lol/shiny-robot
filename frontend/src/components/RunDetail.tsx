import { useEffect, useRef, useState } from 'react';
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

export type RunDetailData = {
  id: string;
  title: string;
  description: string | null;
  createdAt: string;
  status: RunActivity['phase'];
  postings: RunPosting[];
  activities: RunActivity[];
  analysis?: MarketAnalysis | null;
  questions?: string[];
  error?: string;
  hasMore?: boolean;
  broaderKeywords?: string;
};

const analysisVerbs = ['Finding', 'Comparing', 'Summarizing', 'Evaluating', 'Calculating', 'Contemplating', 'Connecting', 'Checking', 'Synthesizing', 'Preparing'];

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

function ActivityPanel({ activities, status }: { activities: RunActivity[]; status: RunDetailData['status'] }) {
  const [verbIndex, setVerbIndex] = useState(2);
  const active = status !== 'completed' && status !== 'failed' && status !== 'interrupted' && status !== 'awaiting_answer';
  const analyzing = active && (status === 'analysing' || status === 'summarizing');
  const current = activities.at(-1);
  const terminalLabel: Partial<Record<RunDetailData['status'], string>> = {
    completed: 'Search complete', failed: 'Search needs attention', interrupted: 'Search interrupted', awaiting_answer: 'Your answer is needed',
  };

  useEffect(() => {
    if (!analyzing) return;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const interval = window.setInterval(() => setVerbIndex((index) => (index + 1) % analysisVerbs.length), 1800);
    return () => window.clearInterval(interval);
  }, [analyzing]);

  return <section className="run-activity" aria-labelledby="run-activity-title">
    <div className="run-activity-heading">
      <span className={`activity-pulse ${active ? 'is-active' : ''}`} aria-hidden="true"><span /></span>
      <div><h2 id="run-activity-title">Activity</h2><p aria-live="polite">{terminalLabel[status] ?? current?.message ?? 'Preparing the search'}</p></div>
    </div>
    <ol className="activity-timeline" aria-label="Run activity">
      {activities.map((event) => <li key={event.id} className={`activity-event activity-${event.phase}`}>
        <span className="activity-event-mark" aria-hidden="true" />
        <div><span className="activity-event-message">{event.message}</span><time dateTime={event.at}>{new Date(event.at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}</time></div>
      </li>)}
    </ol>
    {analyzing && <div className="analysis-whisper" role="status">
      <span className="analysis-orbit" aria-hidden="true"><span /></span>
      <span className="analysis-word" key={analysisVerbs[verbIndex]}>{analysisVerbs[verbIndex]} roles and skills</span>
    </div>}
  </section>;
}

function PostingDialog({ postings, selectedId, onClose }: { postings: RunPosting[]; selectedId: string | null; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());

  useEffect(() => {
    if (selectedId && dialog.current) {
      if (!dialog.current.open) dialog.current.showModal();
      document.getElementById(`source-${selectedId}`)?.scrollIntoView({ block: 'nearest' });
    }
    else if (dialog.current?.open) dialog.current.close();
    return () => { if (dialog.current?.open) dialog.current.close(); };
  }, [selectedId]);

  useEffect(() => setExpandedIds(new Set()), [selectedId]);

  return <dialog ref={dialog} className="posting-dialog" aria-labelledby="posting-dialog-title" onClose={onClose} onClick={(event) => {
    if (event.target === dialog.current) dialog.current?.close();
  }}>
    <header className="posting-dialog-header">
      <h2 id="posting-dialog-title">Matching roles</h2>
      <button className="icon-button" type="button" aria-label="Close posting" onClick={() => dialog.current?.close()}>
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" /></svg>
      </button>
    </header>
    <div className="posting-dialog-body">
      <div className="posting-dialog-grid">{postings.map((posting) => {
        const href = safeHref(posting.url);
        const expanded = expandedIds.has(posting.id);
        return <article className="posting-dialog-card" key={posting.id} id={`source-${posting.id}`}>
          <header className="posting-dialog-card-head"><EmployerMark posting={posting} /><div><h3>{posting.title}</h3><p>{[posting.employer, posting.location].filter(Boolean).join(' · ')}</p></div></header>
          {posting.description && <div className="posting-dialog-card-copy"><p className={expanded ? '' : 'is-clamped'}>{posting.description}</p>
            <button type="button" className="text-action" aria-expanded={expanded} onClick={() => setExpandedIds((ids) => { const next = new Set(ids); if (next.has(posting.id)) next.delete(posting.id); else next.add(posting.id); return next; })}>{expanded ? 'Read less' : 'Read more'}</button>
          </div>}
          <footer className="posting-dialog-card-foot"><span>{posting.source ?? posting.employer}{posting.publishedAt ? ` · ${new Date(posting.publishedAt).toLocaleDateString(undefined, { dateStyle: 'medium' })}` : ''}</span>{href && <a className="view-posting" href={href} target="_blank" rel="noreferrer">View <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 4h9v9M16 4 8 12M14 11v5H4V6h5" /></svg></a>}</footer>
        </article>;
      })}</div>
    </div>
  </dialog>;
}

function EvidenceList({ evidence, postings, openPosting }: { evidence: { jobId: string; quote: string }[]; postings: RunPosting[]; openPosting: (id: string) => void }) {
  return <ul className="report-evidence">{evidence.map((item, index) => {
    const posting = postings.find(({ id }) => id === item.jobId);
    return <li key={`${item.jobId}-${index}`}>
      <blockquote>“{item.quote}”</blockquote>
      {posting && <button type="button" className="text-action" onClick={() => openPosting(posting.id)}>{posting.title} · {posting.employer}</button>}
    </li>;
  })}</ul>;
}

function AnalysisReport({ analysis, postings, onBroaden, broadening, openPosting }: { analysis: MarketAnalysis; postings: RunPosting[]; onBroaden?: () => void; broadening?: boolean; openPosting: (id: string) => void }) {
  return <section className="run-report" aria-labelledby="run-report-title">
    <h2 id="run-report-title">Market brief</h2>
    <p className="run-report-brief">{analysis.brief}</p>
    {analysis.skills.length > 0 && <section className="run-report-group"><h3>Skills in demand</h3>
      {analysis.skills.map((item) => <article className="report-finding" key={item.label}><h4>{item.label}</h4><EvidenceList evidence={item.evidence} postings={postings} openPosting={openPosting} /></article>)}
    </section>}
    {analysis.hiringPatterns.length > 0 && <section className="run-report-group"><h3>Hiring patterns</h3>
      {analysis.hiringPatterns.map((item) => <article className="report-finding" key={item.label}><h4>{item.label}</h4><EvidenceList evidence={item.evidence} postings={postings} openPosting={openPosting} /></article>)}
    </section>}
    {analysis.salary.status === 'insufficient' && <p className="report-note">Insufficient comparable pay evidence.</p>}
    {analysis.salary.status === 'comparable' && analysis.salary.groups.length > 0 && <section className="run-report-group"><h3>Reported compensation</h3>
      {analysis.salary.groups.map((group, index) => <article className="report-finding" key={`${group.currency}-${group.period}-${index}`}>
        <h4>{group.currency} {group.minimum.toLocaleString()}–{group.maximum.toLocaleString()} / {group.period}</h4>
        <p className="report-count">Reported by {group.postingCount} postings</p><EvidenceList evidence={group.evidence} postings={postings} openPosting={openPosting} />
      </article>)}
    </section>}
    {analysis.hiringDifficulty?.status === 'insufficient' && <p className="report-note">{analysis.hiringDifficulty.message}</p>}
    {analysis.broaderKeywords && onBroaden && <button className="broaden-action" type="button" disabled={broadening} onClick={onBroaden}>{broadening ? 'Broadening search…' : 'Broaden search'}</button>}
  </section>;
}

export default function RunDetail({ run, onAnswer, onMore, onBroaden, broadening = false, moreBusy = false }: { run: RunDetailData; onAnswer?: (answer: string) => Promise<void> | void; onMore?: () => void; onBroaden?: () => void; broadening?: boolean; moreBusy?: boolean }) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [answer, setAnswer] = useState('');
  const [answering, setAnswering] = useState(false);

  return <main className="run-workspace">
    <header className="run-topline">
      <a className="run-back-link" href="/runs/"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="m12.5 4.5-5.5 5.5 5.5 5.5" /></svg>All runs</a>
      <time dateTime={run.createdAt}>Started {new Date(run.createdAt).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</time>
    </header>

    <div className="run-detail-grid">
      <section className="run-brief" aria-labelledby="run-title">
        <div className="run-heading-row"><h1 id="run-title">{run.title}</h1><span className={`run-phase run-phase-${run.status}`}>{run.status === 'searching' || run.status === 'planning' ? 'Searching' : run.status === 'summarizing' || run.status === 'analysing' ? 'Summarizing' : run.status === 'completed' ? 'Complete' : run.status === 'awaiting_answer' ? 'Needs your answer' : run.status === 'failed' ? 'Needs attention' : 'Interrupted'}</span></div>
        <p className="run-brief-summary">{run.description}</p>
        {run.questions?.length && <div className="run-inline-message run-inline-question" role="group" aria-label="More detail needed"><strong>One detail will help narrow this down</strong>{run.questions.map((question) => <p key={question}>{question}</p>)}<form onSubmit={async (event) => { event.preventDefault(); if (!answer.trim() || !onAnswer) return; setAnswering(true); try { await onAnswer(answer.trim()); setAnswer(''); } catch { /* The run displays the request error. */ } finally { setAnswering(false); } }}><label htmlFor="run-answer">Your answer</label><div className="run-answer-row"><input id="run-answer" name="answer" value={answer} onChange={(event) => setAnswer(event.target.value)} /><button type="submit" disabled={!answer.trim() || answering}>{answering ? 'Continuing…' : 'Continue search'}</button></div></form></div>}
        {run.error && <p className="run-inline-message run-inline-error" role="alert">{run.error}</p>}
      </section>
      <ActivityPanel activities={run.activities} status={run.status} />
    </div>

    <section className="run-postings" aria-labelledby="run-postings-title">
      <div className="run-postings-heading"><div><h2 id="run-postings-title">Matching roles</h2><p>{run.postings.length} found so far</p></div></div>
      {run.postings.length ? <div className="posting-stack-wrap"><div className="posting-stack" aria-label="Matching job postings">
        {run.postings.map((posting, index) => <button className="posting-stack-card" type="button" id={`posting-${encodeURIComponent(posting.id)}`} key={posting.id} style={{ zIndex: run.postings.length - index }} onClick={() => setSelectedId(posting.id)} aria-label={`Open matching roles, latest is ${posting.title} at ${posting.employer}`}>
          <span className="posting-stack-topline"><span>{posting.source ?? 'Employer posting'}</span><span>{index === 0 ? 'Newest' : 'Posting'}</span></span>
          <span className="posting-stack-title">{posting.title}</span>
          <span className="posting-stack-employer"><EmployerMark posting={posting} /><span>{posting.employer}<small>{posting.location}</small></span></span>
          <span className="posting-stack-open">Read posting <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m7.5 4.5 5.5 5.5-5.5 5.5" /></svg></span>
        </button>)}
      </div></div> : <p className="run-postings-empty">Postings will appear here as they’re found.</p>}
      {run.hasMore && onMore && <button className="broaden-action" type="button" disabled={moreBusy} onClick={onMore}>{moreBusy ? 'Looking for more…' : 'Load more postings'}</button>}
    </section>
    {run.analysis && <AnalysisReport analysis={run.analysis} postings={run.postings} onBroaden={onBroaden} broadening={broadening} openPosting={setSelectedId} />}
    <PostingDialog postings={run.postings} selectedId={selectedId} onClose={() => setSelectedId(null)} />
  </main>;
}
