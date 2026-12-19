import { ApiError, http } from '@/lib/http';
import type {
  AgentEvent,
  CitizenUpdateDraft,
  CityPulse,
  CreateRunBody,
  Explanation,
  KnowledgeAnswer,
  ManagementReport,
  Plan,
  PolicyId,
  ReportListItem,
  ReportPeriod,
  RunResponse,
  ScenarioResult,
} from '@/domain/agent-types';

/** A fresh key per user action; retries of the same action reuse it. */
export const newIdempotencyKey = (): string =>
  typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `k-${Date.now()}-${Math.random().toString(16).slice(2)}`;

async function must<T>(p: Promise<T | undefined>): Promise<T> {
  const value = await p;
  if (value === undefined) throw new ApiError(500, 'حصلت مشكلة، جرّب تاني');
  return value;
}

export const createRun = (body: CreateRunBody, key: string) =>
  must(http<RunResponse>('POST', '/admin/agent/runs', body, { 'Idempotency-Key': key }));

export const replan = (planId: string, body: Omit<CreateRunBody, 'district' | 'serviceDate'>, key: string) =>
  must(http<RunResponse>('POST', `/admin/agent/plans/${encodeURIComponent(planId)}/replan`, body, { 'Idempotency-Key': key }));

export function approvePlan(plan: Plan, policy: PolicyId, key: string) {
  const alt = plan.alternatives.find((a) => a.policy === policy);
  if (!alt?.artifactHash) throw new ApiError(409, 'الخطة دي مش صالحة للاعتماد');
  return must(
    http<{ plan: Plan; replayed: boolean }>(
      'POST',
      `/admin/agent/plans/${encodeURIComponent(plan.planId)}/approve`,
      {
        expectedRevision: plan.revision,
        selectedPolicy: policy,
        artifactHash: alt.artifactHash,
        snapshotFingerprint: plan.snapshot.fingerprint,
      },
      { 'Idempotency-Key': key },
    ),
  );
}

export const rejectPlan = (plan: Plan, comment?: string) =>
  must(
    http<{ plan: Plan }>('POST', `/admin/agent/plans/${encodeURIComponent(plan.planId)}/reject`, {
      expectedRevision: plan.revision,
      ...(comment ? { comment } : {}),
    }),
  );

export const explainDeferral = (planId: string, policy: PolicyId, pickupId?: string) =>
  must(
    http<Explanation>('POST', `/admin/agent/plans/${encodeURIComponent(planId)}/explain`, {
      policy,
      ...(pickupId ? { pickupId } : {}),
    }),
  );

export const runScenario = (planId: string, change: { vehicleCount?: number; capacityKg?: number; policy?: PolicyId }) =>
  must(http<ScenarioResult>('POST', `/admin/agent/plans/${encodeURIComponent(planId)}/scenarios`, change));

export const listEvents = async () =>
  (await http<{ items: AgentEvent[] }>('GET', '/admin/agent/events?status=open'))?.items ?? [];

export const scanEvents = () => must(http<{ created: string[]; resolved: string[]; suppressed: number }>('POST', '/admin/agent/events/scan'));

export const dismissEvent = (id: string) => must(http<AgentEvent>('POST', `/admin/agent/events/${encodeURIComponent(id)}/dismiss`));

export const getCityPulse = () => must(http<CityPulse>('GET', '/admin/citypulse'));

export const createReport = (period: ReportPeriod) => must(http<ManagementReport>('POST', '/admin/agent/reports', { period }));

export const listReports = async () => (await http<{ items: ReportListItem[] }>('GET', '/admin/agent/reports'))?.items ?? [];

export const getReport = (id: string) => must(http<ManagementReport>('GET', `/admin/agent/reports/${encodeURIComponent(id)}`));

export const askKnowledge = (question: string) => must(http<KnowledgeAnswer>('POST', '/admin/agent/ask', { question }));

export const draftCitizenUpdate = (incidentId: string, note?: string) =>
  must(http<CitizenUpdateDraft>('POST', `/admin/incidents/${encodeURIComponent(incidentId)}/update-draft`, note ? { note } : {}));

export const sendCitizenUpdate = (incidentId: string, body: { textAr: string; stateToken: string }, key: string) =>
  must(
    http<{ incidentId: string; sentTo: number; replayed: boolean }>('POST', `/admin/incidents/${encodeURIComponent(incidentId)}/updates`, body, {
      'Idempotency-Key': key,
    }),
  );

/** Arabic text for API failures that matter on this screen (409 = stale/expired/superseded). */
export function agentErrorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 409) return `الخطة اتغيرت أو انتهت صلاحيتها: ${e.message}. اعمل خطة جديدة ببيانات محدثة.`;
    if (e.status === 429) return 'طلبات كتير ورا بعض، استنى دقيقة وجرّب تاني.';
    return e.message;
  }
  return 'حصلت مشكلة، جرّب تاني';
}
