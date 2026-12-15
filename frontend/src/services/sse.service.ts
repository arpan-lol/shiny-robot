import type { GeoLocation } from '../lib/geography';

export interface ScoutIntake {
  request?: string;
  role?: string;
  location?: string;
  country?: string;
  places?: Pick<GeoLocation, 'id' | 'name' | 'region' | 'country' | 'kind'>[];
  seniority?: string;
  workArrangement?: string | null;
  currency?: string | null;
  sources?: string[] | null;
  targetPostings?: number | null;
}

export interface JobPosting {
  source?: string;
  id: string;
  title: string;
  company?: string | null;
  location?: string | null;
  url?: string | null;
  description?: string | null;
  salaryMin?: number | null;
  salaryMax?: number | null;
  salaryPredicted?: boolean | null;
  created?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  cohorts?: string[];
}

export type RunRequest = ScoutIntake | { threadId: string; answer: string } | { threadId: string; analyse: true } | { threadId: string; rerun: true };

export interface AnalysisEvidence { jobId: string; quote: string }
export type EvidenceConfidence = 'High' | 'Medium' | 'Low';
export interface AnalysisFinding {
  label: string; evidence: AnalysisEvidence[]; postingCount?: number; confidence?: EvidenceConfidence;
}
export interface SalaryGroup {
  currency: string; period: string; postingCount: number; minimum: number; maximum: number; evidence: AnalysisEvidence[];
  confidence?: EvidenceConfidence;
  lowerBoundDistribution?: { median: number; q1: number; q3: number } | null;
  upperBoundDistribution?: { median: number; q1: number; q3: number } | null;
}
export interface PayDisclosure {
  reviewedPostingCount: number; disclosedPostingCount: number; comparablePostingCount: number;
  rate: number | null; evidence: AnalysisEvidence[];
}
export interface AnnualPayObservation extends AnalysisEvidence {
  currency: string;
  kind: 'range' | 'fixed' | 'minimum' | 'maximum' | 'midpoint';
  minimum: number | null;
  maximum: number | null;
  estimated?: boolean;
  periodAssumed?: boolean;
}
export interface ReportDimensions {
  workArrangements: Array<{ label: string; postingCount: number; evidence: AnalysisEvidence[] }>;
  qualifications: Array<{ label: string; requiredPostingCount: number; preferredPostingCount: number; requiredEvidence: AnalysisEvidence[]; preferredEvidence: AnalysisEvidence[] }>;
  experienceByRoleLevel?: Array<{ level: string; postingCount: number; minimumYears: number; medianYears: number; maximumYears: number; evidence: AnalysisEvidence[] }>;
  experienceDistribution?: { reviewedPostingCount: number; postingCount: number; medianMinimumYears: number | null; groups: Array<{ minimumYears: number; postingCount: number; evidence: AnalysisEvidence[] }> };
}
export interface MarketAnalysis {
  postingCount: number; brief: string; marketPerspective?: string; jobDescription?: string; skills: AnalysisFinding[];
  report?: { exploredPostingCount?: number };
  requestedCurrency?: string;
  salary: { status: 'comparable' | 'insufficient'; groups: SalaryGroup[]; disclosure?: PayDisclosure | null; annualObservations?: AnnualPayObservation[] };
  reviewedPostingCount?: number;
  reportDimensions?: ReportDimensions;
  recommendations?: {
    titles: (AnalysisFinding & { postingCount: number })[];
    payBands: SalaryGroup[];
    topSkills: AnalysisFinding[];
  };
  runNotes?: {
    postingCount: number;
    morePagesAvailable: boolean;
    keywords: string;
    markets: string[];
    clarifications: { questions: string[]; answer: string }[];
    assumptions: string[];
  };
  observedDemand?: { postingCount: number; employerCount: number; topEmployers?: { name: string; postingCount: number }[]; datedPostingCount?: number; unknownDateCount?: number; earliestPostedAt?: string; latestPostedAt?: string };
  hiringOutlook?: {
    label: 'Favourable' | 'Competitive' | 'Hard to fill' | 'Insufficient evidence';
    reason: string;
    evidence?: AnalysisEvidence[];
  };
  consultantBrief?: {
    marketRead: string;
    rolePositioning: string;
    requirements: string;
    compensation: string;
    publicationPlan: string;
    clientDecisions: string;
  };
  hiringDifficulty?: { status: 'assessed' | 'insufficient' | 'unavailable'; message: string }; markdown?: string;
}

type EndStatus = 'retrieved' | 'empty' | 'failed' | 'unavailable' | 'analysed' | 'analysis_failed';

type EventPayloads = {
  run: { threadId: string };
  questions: { questions: string[]; fields?: { id: string; label: string; type: 'text' | 'select'; options: string[] }[] };
  job: JobPosting;
  analysis: MarketAnalysis;
  end: { status: EndStatus; message?: string };
};

export type RunEvent = {
  [Name in keyof EventPayloads]: { name: Name; data: EventPayloads[Name] }
}[keyof EventPayloads];

function parseEvent(name: string, data: string[]): RunEvent | undefined {
  switch (name) {
    case 'run':
    case 'questions':
    case 'job':
    case 'analysis':
    case 'end':
      if (data.length) return { name, data: JSON.parse(data.join('\n')) };
      break;
  }
}

export async function* streamRun(request: RunRequest, signal: AbortSignal): AsyncGenerator<RunEvent> {
  const response = await fetch('/api/runs/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok) throw new Error("The service could not start this run. Try again.");
  if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
    throw new Error('The scout did not receive an event stream.');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let name = '';
  let data: string[] = [];

  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });

      // Keep a trailing CR until the next chunk can distinguish CR from CRLF.
      const newline = done ? /\r\n|\r|\n/ : /\r\n|\r(?!$)|\n/;
      let boundary: RegExpExecArray | null;
      while ((boundary = newline.exec(buffer))) {
        const line = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);

        if (!line) {
          const event = parseEvent(name, data);
          name = '';
          data = [];
          if (!event) continue;

          yield event;
          if (event.name === 'questions' || event.name === 'end') return;
          continue;
        }

        const [field] = line.split(':', 1);
        const content = line.length === field.length ? '' : line.slice(field.length + 1).replace(/^ /, '');
        if (field === 'event') name = content;
        if (field === 'data') data.push(content);
      }

      if (done) throw new Error('The stream ended before the scout finished the request.');
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
