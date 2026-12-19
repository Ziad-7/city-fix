/** CityBrain agent API shapes (see docs/api-contract.md, "CityBrain agents"). */

export type PolicyId = 'oldest_first' | 'smallest_first';
export type RunStatus = 'needs_input' | 'ready' | 'degraded' | 'failed';
export type Source = 'model' | 'mixed' | 'fallback';
export type Role = 'citybrain' | 'cityops' | 'citycycle' | 'fixfirst';

export interface Depot {
  lat: number;
  lng: number;
}

export interface Constraints {
  vehicleCount?: number;
  capacityKg?: number;
  depot?: Depot;
}

export interface CreateRunBody {
  goal?: string;
  district?: string;
  serviceDate?: string;
  constraints: Constraints;
  confirmInterpreted?: boolean;
  capacityScope?: 'per_vehicle' | 'total';
}

export interface Totals {
  servedCount: number;
  eligibleCount: number;
  householdsServed: number;
  estimatedKg: number;
  deferredCount: number;
  excludedCount: number;
  oldestDeferredAgeDays: number | null;
  distanceMeters: number;
  vehiclesUsed: number;
}

export interface Deferred {
  pickupId: string;
  reason: string;
  ageDays: number;
  estimatedKg: number;
  lat?: number;
  lng?: number;
  priorDeferrals?: number;
  historyNoteAr?: string;
}

export interface RouteStop {
  pickupId: string;
  lat: number;
  lng: number;
}

export interface Alternative {
  policy: PolicyId;
  labelAr: string;
  status: 'valid' | 'invalid' | 'unavailable' | 'failed';
  reasonCode?: string;
  artifactHash?: string;
  routes?: { vehicleIndex: number; pickupIds: string[]; loadKg: number; distanceMeters: number; stops: RouteStop[] }[];
  served?: string[];
  deferred?: Deferred[];
  oldestDeferredId?: string | null;
  totals?: Totals;
  solverReused?: boolean;
  solverDroppedCount?: number;
}

export interface ComparisonRow {
  metric: keyof Totals;
  [policy: string]: number | string | null;
}

export interface Plan {
  planId: string;
  lineageId: string;
  revision: number;
  parentPlanId: string | null;
  district: string;
  serviceDate: string;
  constraints: Required<Constraints>;
  snapshot: { takenAt: string; fingerprint: string; eligibleCount: number; excluded: { pickupId: string; reason: string }[]; omittedCount: number };
  expiresAt: string;
  alternatives: Alternative[];
  selectedPolicy: PolicyId | null;
  recommendedPolicy: PolicyId;
  comparison: { available: boolean; noDifference: boolean | null; rows: ComparisonRow[] };
  summaryAr: string;
  summarySource: string;
  approvalStatus: 'draft' | 'approved' | 'rejected' | 'superseded';
  revisionComparison?: {
    parentPlanId: string;
    dataChanges: { noLongerAvailable: string[]; newlyEligible: string[] };
    byPolicy: { policy: PolicyId; nowDeferred: string[]; nowServed: string[]; servedCount: [number, number]; estimatedKg: [number, number]; distanceMeters: [number, number] }[];
  };
}

export interface AgentTaskView {
  taskId: string;
  parentTaskId: string | null;
  role: Role;
  status: string;
  provenance: 'model' | 'fallback';
  failureCode: string | null;
  evidenceRefs: string[];
  summaryAr?: string;
}

export interface Question {
  field: string;
  questionAr: string;
  options: (string | number)[];
}

export interface RunResponse {
  runId: string;
  intent: string;
  status: RunStatus;
  source: Source;
  reasonCode: string | null;
  missingFields: string[];
  questions?: Question[];
  interpreted?: Record<string, unknown>;
  /** Values the model read from the goal. Shown with the quoted words; they count only once sent back as form values. */
  modelSuggested?: Partial<Record<'vehicleCount' | 'capacityKg', { value: number; quote: string }>>;
  conflicts?: { field: string; form: unknown; goal: unknown }[];
  agents: { role: Role; participated: boolean; required?: boolean; provenance: string | null }[];
  tasks: AgentTaskView[];
  plan: Plan | null;
  findings?: Record<string, unknown>;
  providerUsage: { modelCalls: number; toolCalls: number; solves: number; provider: string | null; model: string | null };
}

export interface Explanation {
  planId: string;
  policy: PolicyId;
  pickupId: string | null;
  textAr: string;
  source: 'model' | 'template';
  fallbackReason?: string | null;
  facts: Record<string, unknown> | null;
  evidenceIds?: string[];
  role: Role;
  generatedAt: string;
}

export interface ScenarioResult {
  planId: string;
  parentPlanId: string;
  isSimulation: true;
  assumption: { field: string; from: unknown; to: unknown };
  alternatives: Alternative[];
  effects: { policy: PolicyId; comparedWith: PolicyId; effectType: 'fleet' | 'policy'; changedPickupIds: string[]; servedCount: [number, number]; estimatedKg: [number, number]; oldestDeferredAgeDays: [number | null, number | null]; distanceMeters: [number, number]; unchanged: boolean }[];
  note: string;
}

export interface AgentEvent {
  eventId: string;
  status: string;
  synthetic: boolean;
  evidence: { workOrderId: string; incidentId: string; hoursLate: number; departmentId: string };
  advisory: { titleAr: string; textAr: string } | null;
  detectedAt: string | null;
}

// --- CityPulse ---------------------------------------------------------------------------------

export interface SeriesForecast {
  history: number[];
  status: 'ok' | 'insufficient_data';
  weeks: number;
  expected: number | null;
  low: number | null;
  high: number | null;
  method: 'moving_mean_4w' | 'last_week' | null;
  backtest: { n: number; mae: number; naiveMae: number; rangeCovered: number } | null;
  aboveExpected: boolean;
}

export interface DueRisk {
  incidentId: string;
  categoryId: string;
  labelAr: string;
  departmentId: string | null;
  hoursLeft: number;
  chanceLate: number | null;
  level: 'high' | 'medium' | 'low';
  basis: 'category' | 'department' | 'all' | 'rule';
  resolvedSamples: number;
}

export interface PulseHotspot {
  categoryId: string;
  labelAr: string;
  lat: number;
  lng: number;
  thisWeek: number;
  weekBefore: number;
  growing: boolean;
  incidentIds: string[];
}

export interface CityPulse {
  version: string;
  generatedAt: string;
  scope: string;
  horizonHours: number;
  /** Labelled synthetic history included in the counts (demo databases only). */
  syntheticReports: number;
  volume: { total: SeriesForecast; categories: (SeriesForecast & { categoryId: string; labelAr: string })[] };
  sla: { openNotLate: number; byLevel: Partial<Record<'high' | 'medium' | 'low', number>>; items: DueRisk[] };
  hotspots: PulseHotspot[];
  bins: {
    total: number;
    withForecast: number;
    fillingSoon: { binId: string; name: string; isSimulated: boolean; currentFillPct: number; hoursToFull: number; sampleCount: number }[];
  };
}

// --- management reports ------------------------------------------------------------------------

export type ReportPeriod = 'day' | 'week' | 'month';

export interface ReportFact {
  id: string;
  labelAr: string;
  value: number | string | null;
  display: string;
  source: string;
  previous?: number | null;
  changeDisplay?: string;
}

export interface ManagementReport {
  reportId: string;
  generatedAt: string;
  period: ReportPeriod;
  periodLabelAr: string;
  from: string;
  to: string;
  /** Labelled synthetic history behind the forecast facts (demo databases only). */
  syntheticReports?: number;
  facts: ReportFact[];
  sections: { id: string; titleAr: string; textAr: string; factIds: string[] }[];
  attention: { incidentId: string; titleAr: string; departmentAr: string | null; hoursLate: number; priorityScore: number }[];
  source: 'model' | 'template';
  model: string | null;
  fallbackReason: string | null;
}

export type ReportListItem = Pick<ManagementReport, 'reportId' | 'generatedAt' | 'period' | 'periodLabelAr' | 'source'>;

// --- municipal knowledge -----------------------------------------------------------------------

export interface KnowledgePassage {
  id: string;
  titleAr: string;
  textAr: string;
  kind?: string;
  source?: string;
  url?: string;
  checkedOn?: string;
}

export interface KnowledgeAnswer {
  question: string;
  answered: boolean;
  sentences: { textAr: string; citations: string[] }[];
  textAr: string;
  source: 'model' | 'passage' | 'none';
  model: string | null;
  fallbackReason: string | null;
  retrieval: string;
  noteAr: string;
  emergencyAr: string | null;
  passages: KnowledgePassage[];
}

// --- citizen updates ---------------------------------------------------------------------------

export interface CitizenUpdateDraft {
  incidentId: string;
  textAr: string;
  previewAr: string;
  source: 'model' | 'template';
  model: string | null;
  fallbackReason: string | null;
  stateToken: string;
  recipients: { total: number; reporters: number; followers: number };
  warnings: string[];
  sent: false;
}
