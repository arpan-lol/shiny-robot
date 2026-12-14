import { useEffect, useMemo, useRef, useState } from 'react';
import { scaleLinear } from 'd3-scale';
import { select } from 'd3-selection';
import { zoom, zoomIdentity, type ZoomBehavior, type ZoomTransform } from 'd3-zoom';
import type { AnnualPayObservation } from '../services/sse.service';
import type { RunPosting } from './RunDetail';
import './annual-pay-chart.css';

type OpenPosting = (id: string, quote?: string, findingId?: string) => void;
type Props = { currency: string; observations: AnnualPayObservation[]; postings: RunPosting[]; openPosting?: OpenPosting };
type Tooltip = { observation: AnnualPayObservation; y: number; below: boolean };

function amountOf(item: AnnualPayObservation) {
  const { minimum, maximum, kind } = item;
  if (kind === 'minimum') return minimum;
  if (kind === 'maximum') return maximum;
  if (kind === 'midpoint' && minimum !== null && maximum !== null) return (minimum + maximum) / 2;
  return minimum ?? maximum;
}

export function isPlottableAnnualObservation(item: AnnualPayObservation) {
  const value = amountOf(item);
  if (item.kind === 'range') return item.minimum !== null && item.maximum !== null && Number.isFinite(item.minimum) && Number.isFinite(item.maximum) && item.minimum > 0 && item.maximum >= item.minimum;
  return value !== null && Number.isFinite(value) && value > 0;
}

export default function AnnualPayChart({ currency, observations, postings, openPosting }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const dragOrigin = useRef<{ clientX: number; scrollLeft: number } | null>(null);
  const zoomRef = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const [transform, setTransform] = useState<ZoomTransform>(zoomIdentity);
  const [tooltip, setTooltip] = useState<Tooltip | null>(null);
  const [scrollLeft, setScrollLeft] = useState(0);
  const postingById = useMemo(() => new Map(postings.map((posting) => [posting.id, posting])), [postings]);
  const valid = useMemo(() => observations.filter(isPlottableAnnualObservation), [observations]);
  const locale = currency === 'INR' ? 'en-IN' : undefined;
  const format = useMemo(() => new Intl.NumberFormat(locale, { style: 'currency', currency, maximumFractionDigits: 0 }), [currency, locale]);
  const axisFormat = useMemo(() => new Intl.NumberFormat(locale, { style: 'currency', currency, notation: 'compact' }), [currency, locale]);
  const maxValue = Math.max(0, ...valid.flatMap((item) => item.kind === 'range' ? [item.minimum!, item.maximum!] : [amountOf(item)!]));
  const maxDomain = maxValue > 0 ? maxValue * 1.08 : 1;
  const top = 18, bottom = 312, left = Math.max(108, ...Array.from({ length: 7 }, (_, index) => axisFormat.format(maxDomain * index / 6).length * 10.5 + 27));
  const columnWidth = 48;
  const width = left + Math.max(1, valid.length) * columnWidth + 8;
  const height = bottom + 24;
  const baseY = useMemo(() => scaleLinear().domain([0, maxDomain]).range([bottom, top]), [maxDomain]);
  const yScale = transform.rescaleY(baseY);
  const ticks = yScale.ticks(6);
  const payLabels = { range: 'Range', fixed: 'Fixed', minimum: 'Minimum only', maximum: 'Maximum only', midpoint: 'Midpoint' };
  const markKinds = new Set(valid.map(({ kind }) => kind));

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const behavior = zoom<SVGSVGElement, unknown>()
      .extent([[left, top], [width, bottom]])
      .translateExtent([[left, top], [width, bottom]])
      .scaleExtent([1, Infinity])
      .filter((event) => event.type === 'wheel'
        ? !event.shiftKey && (event.deltaY !== 0 || event.deltaX === 0)
        : event.type === 'mousedown' ? event.button === 0
          : event.type === 'touchstart' ? 'touches' in event && event.touches.length > 1
            : event.type === 'touchmove' && 'touches' in event && event.touches.length > 1)
      .on('start', (event) => {
        if (event.sourceEvent?.type === 'mousedown') dragOrigin.current = { clientX: event.sourceEvent.clientX, scrollLeft: scrollRef.current?.scrollLeft ?? 0 };
      })
      .on('zoom', (event) => {
        setTransform(event.transform);
        if (dragOrigin.current && event.sourceEvent?.type === 'mousemove' && scrollRef.current) {
          scrollRef.current.scrollLeft = dragOrigin.current.scrollLeft - (event.sourceEvent.clientX - dragOrigin.current.clientX);
        }
      })
      .on('end', (event) => { if (event.sourceEvent?.type === 'mouseup') dragOrigin.current = null; });
    const defaultConstrain = behavior.constrain();
    behavior.constrain((current, extent, translateExtent) => {
      const fixedX = zoomIdentity.translate(0, current.y).scale(current.k);
      const bounded = defaultConstrain(fixedX, extent, translateExtent);
      return zoomIdentity.translate(0, bounded.y).scale(bounded.k);
    });
    zoomRef.current = behavior;
    select(svg).call(behavior).on('dblclick.zoom', null);
    return () => { select(svg).on('.zoom', null); zoomRef.current = null; };
  }, [left, width]);

  const resetZoom = () => {
    if (svgRef.current && zoomRef.current) select(svgRef.current).call(zoomRef.current.transform, zoomIdentity);
    setTooltip(null);
  };
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Escape') setTooltip(null); };
    hostRef.current?.addEventListener('keydown', onKeyDown);
    return () => hostRef.current?.removeEventListener('keydown', onKeyDown);
  }, []);

  const showTooltip = (observation: AnnualPayObservation, target: Element, point?: { clientY: number }) => {
    const rect = hostRef.current?.getBoundingClientRect();
    if (!rect) return;
    const targetRect = target.getBoundingClientRect();
    const y = (point?.clientY ?? targetRect.top) - rect.top;
    setTooltip({ observation, y, below: y < rect.height / 2 });
  };
  const annualAmount = (item: AnnualPayObservation) => {
    const value = format.format(amountOf(item)!);
    if (item.kind === 'minimum') return `at least ${value}`;
    if (item.kind === 'maximum') return `up to ${value}`;
    if (item.kind === 'range') return `${format.format(item.minimum!)}–${format.format(item.maximum!)}`;
    return item.kind === 'midpoint' ? `${value} midpoint` : value;
  };
  const assumption = (item: AnnualPayObservation) => item.periodAssumed ? 'Annual pay period assumed' : item.estimated ? 'Estimated annual amount' : '';
  const tooltipPosting = tooltip ? postingById.get(tooltip.observation.jobId) : undefined;

  return <section className="annual-pay-group" aria-labelledby={`annual-pay-${encodeURIComponent(currency)}`}>
    <div className="annual-pay-heading">
      <h3 id={`annual-pay-${encodeURIComponent(currency)}`}>{currency} per year</h3>
    </div>
    {valid.length > 0 && <>
      <ul className="annual-pay-legend" aria-label="Pay mark legend">
        {[...markKinds].map((kind) => <li key={kind}><span className={`annual-pay-symbol is-${kind}`} aria-hidden="true" />{payLabels[kind]}</li>)}
        {valid.some(({ estimated }) => estimated) && <li><span className="annual-pay-symbol is-estimated" aria-hidden="true" />Estimated annual amount</li>}
      </ul>
      <div className="annual-pay-host" ref={hostRef}>
        <div className="annual-pay-scroll" ref={scrollRef} onScroll={(event) => setScrollLeft(event.currentTarget.scrollLeft)}>
          <svg ref={svgRef} className="annual-pay-svg" role="group" tabIndex={0} aria-label={`Annual advertised pay in ${currency} by job posting. Drag to move the pay scale; scroll to zoom; pinch on touch screens; press Home to restore the full view and use arrow keys to move the scale.`} width={width} height={height} viewBox={`0 0 ${width} ${height}`} xmlns="http://www.w3.org/2000/svg" onKeyDown={(event) => {
            if (event.key === 'Home') { event.preventDefault(); resetZoom(); }
            else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') { event.preventDefault(); if (svgRef.current && zoomRef.current) select(svgRef.current).call(zoomRef.current.translateBy, 0, (event.key === 'ArrowUp' ? 1 : -1) * (bottom - top) / 6); }
          }}>
            <defs><clipPath id={`annual-pay-clip-${encodeURIComponent(currency)}`}><rect x={left + scrollLeft} y={top} width={Math.max(0, width - left - scrollLeft)} height={bottom - top} /></clipPath></defs>
            <g clipPath={`url(#annual-pay-clip-${encodeURIComponent(currency)})`}>
              {ticks.map((tick) => <line className="annual-pay-gridline" key={tick} x1={left + scrollLeft} x2={width} y1={yScale(tick)} y2={yScale(tick)} />)}
              <line className="annual-pay-baseline" x1={left + scrollLeft} x2={width} y1={yScale(0)} y2={yScale(0)} />
              {valid.map((item, index) => {
                const x = left + index * columnWidth + columnWidth / 2;
                const value = amountOf(item) ?? 0;
                const low = item.kind === 'range' ? item.minimum! : value;
                const high = item.kind === 'range' ? item.maximum! : value;
                const posting = postingById.get(item.jobId);
                const label = `${posting?.title ?? 'Posting'} at ${posting?.employer ?? 'employer'}: ${annualAmount(item)} per year${assumption(item) ? `. ${assumption(item)}` : ''}`;
                const plottedY = yScale(value);
                return <g className={`annual-pay-mark is-${item.kind}${item.estimated ? ' is-estimated' : ''}`} key={item.jobId}
                  role="graphics-symbol" tabIndex={0} aria-label={label} aria-describedby={tooltip?.observation.jobId === item.jobId ? `annual-pay-tooltip-${encodeURIComponent(currency)}` : undefined}
                  onClick={() => openPosting?.(item.jobId, item.quote)} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openPosting?.(item.jobId, item.quote); } }}
                  onPointerEnter={(event) => showTooltip(item, event.currentTarget, event)} onPointerMove={(event) => showTooltip(item, event.currentTarget, event)} onPointerLeave={() => setTooltip(null)}
                  onFocus={(event) => showTooltip(item, event.currentTarget)} onBlur={() => setTooltip(null)}>
                  {item.kind === 'range' && <><rect className="annual-pay-range" x={x - 4} y={yScale(high)} width="8" height={Math.max(0, yScale(low) - yScale(high))} /><rect className="annual-pay-hit-area" x={x - 12} y={(yScale(high) + yScale(low)) / 2 - Math.max(14, yScale(low) - yScale(high)) / 2} width="24" height={Math.max(14, yScale(low) - yScale(high))} /></>}
                  {item.kind === 'fixed' && <circle cx={x} cy={yScale(low)} r="5" />}
                  {item.kind !== 'range' && <circle className="annual-pay-hit-area" cx={x} cy={yScale(value)} r="10" />}
                  {item.kind === 'minimum' && <path d={`M ${x} ${plottedY - 3} l 3 6 h -6 z`} />}
                  {item.kind === 'maximum' && <path d={`M ${x - 3} ${plottedY - 3} h 6 l -3 6 z`} />}
                  {item.kind === 'midpoint' && <path d={`M ${x} ${yScale(low) - 5} l 5 5 -5 5 -5 -5 z`} />}
                </g>;
              })}
            </g>
            <g className="annual-pay-sticky-axis" transform={`translate(${scrollLeft},0)`} aria-hidden="true">
              <text className="annual-pay-axis-title" transform={`translate(13 ${(top + bottom) / 2}) rotate(-90)`}>Annual advertised pay</text>
              {ticks.map((tick) => <text className="annual-pay-tick" key={tick} x={left - 7} y={yScale(tick) + 4} textAnchor="end">{axisFormat.format(tick)}</text>)}
            </g>
          </svg>
          <div className="annual-pay-posting-labels" style={{ minWidth: width, paddingInlineStart: left }}>
            {valid.map((item) => {
              const posting = postingById.get(item.jobId);
              const employer = posting?.employer ?? 'Source posting';
              const label = `${posting?.title ?? 'Posting'} at ${employer}: ${annualAmount(item)} per year${assumption(item) ? `. ${assumption(item)}` : ''}`;
              const content = <>{posting?.logoUrl && <img src={posting.logoUrl} alt="" />}<span>{employer}</span></>;
              return <span className="annual-pay-posting-label-slot" style={{ width: columnWidth }} key={item.jobId}>
                {posting && openPosting
                  ? <button type="button" className="annual-pay-posting-label source-citation" aria-label={label} aria-describedby={tooltip?.observation.jobId === item.jobId ? `annual-pay-tooltip-${encodeURIComponent(currency)}` : undefined} onClick={() => openPosting(item.jobId, item.quote)} onPointerEnter={(event) => showTooltip(item, event.currentTarget)} onPointerLeave={() => setTooltip(null)} onFocus={(event) => showTooltip(item, event.currentTarget)} onBlur={() => setTooltip(null)}>{content}</button>
                  : <span className="annual-pay-posting-label" aria-label={label} tabIndex={0} onPointerEnter={(event) => showTooltip(item, event.currentTarget)} onPointerLeave={() => setTooltip(null)} onFocus={(event) => showTooltip(item, event.currentTarget)} onBlur={() => setTooltip(null)}>{content}</span>}
              </span>;
            })}
          </div>
        </div>
        {tooltip && <div id={`annual-pay-tooltip-${encodeURIComponent(currency)}`} className={`annual-pay-tooltip${tooltip.below ? ' is-below' : ''}`} role="tooltip" style={{ top: tooltip.y }}>
          <strong>{tooltipPosting?.title ?? 'Source posting'}</strong>
          <span>{tooltipPosting?.employer ?? 'Employer unavailable'}</span>
          <span>{annualAmount(tooltip.observation)} per year</span>
          {assumption(tooltip.observation) && <span>{assumption(tooltip.observation)}</span>}
          {tooltip.observation.quote && <q>{tooltip.observation.quote}</q>}
        </div>}
      </div>
      <p className="annual-pay-x-title">Job postings</p>
    </>}
  </section>;
}
