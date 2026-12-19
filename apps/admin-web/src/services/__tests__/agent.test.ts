import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/lib/http';
import type { Plan } from '@/domain/agent-types';
import { agentErrorMessage, approvePlan, askKnowledge, createReport, createRun, draftCitizenUpdate, sendCitizenUpdate } from '../agent';

const ok = (body: unknown) => vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status: 200 })));

afterEach(() => vi.unstubAllGlobals());

const PLAN = {
  planId: 'PLN-1',
  revision: 2,
  snapshot: { fingerprint: 'f'.repeat(64) },
  alternatives: [{ policy: 'oldest_first', status: 'valid', artifactHash: 'a'.repeat(64) }],
} as unknown as Plan;

describe('CityBrain agent service', () => {
  it('sends the idempotency key with a new run', async () => {
    const f = ok({ runId: 'RUN-1' });
    vi.stubGlobal('fetch', f);
    await createRun({ goal: 'x', constraints: {} }, 'key-1');
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/admin\/agent\/runs$/);
    expect((init.headers as Record<string, string>)['Idempotency-Key']).toBe('key-1');
  });

  it('binds approval to revision, policy, artifact hash and snapshot', async () => {
    const f = ok({ plan: PLAN, replayed: false });
    vi.stubGlobal('fetch', f);
    await approvePlan(PLAN, 'oldest_first', 'k');
    const body = JSON.parse((f.mock.calls[0] as unknown as [string, RequestInit])[1].body as string);
    expect(body).toEqual({
      expectedRevision: 2,
      selectedPolicy: 'oldest_first',
      artifactHash: 'a'.repeat(64),
      snapshotFingerprint: 'f'.repeat(64),
    });
  });

  it('refuses to approve a policy without a validated artifact', () => {
    expect(() => approvePlan(PLAN, 'smallest_first', 'k')).toThrow(ApiError);
  });

  it('explains stale plans and rate limits in Arabic', () => {
    expect(agentErrorMessage(new ApiError(409, 'plan expired'))).toContain('اعمل خطة جديدة');
    expect(agentErrorMessage(new ApiError(429, 'x'))).toContain('استنى دقيقة');
  });

  it('asks, reports and drafts through their own endpoints', async () => {
    const f = ok({ items: [] });
    vi.stubGlobal('fetch', f);
    await createReport('week').catch(() => undefined);
    f.mockImplementation(() => Promise.resolve(new Response('{}', { status: 200 })));
    await askKnowledge('سؤال');
    await draftCitizenUpdate('INC-1');
    const calls = f.mock.calls as unknown as [string, RequestInit][];
    expect(calls.map(([u]) => u.replace(/^https?:\/\/[^/]+/, ''))).toEqual(['/admin/agent/reports', '/admin/agent/ask', '/admin/incidents/INC-1/update-draft']);
    expect(JSON.parse(calls[0][1].body as string)).toEqual({ period: 'week' });
  });

  it('sends a citizen update with its state token and idempotency key', async () => {
    const f = ok({ incidentId: 'INC-1', sentTo: 2, replayed: false });
    vi.stubGlobal('fetch', f);
    await sendCitizenUpdate('INC-1', { textAr: 'أهلا', stateToken: 't'.repeat(32) }, 'key-9');
    const [, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>)['Idempotency-Key']).toBe('key-9');
    expect(JSON.parse(init.body as string)).toEqual({ textAr: 'أهلا', stateToken: 't'.repeat(32) });
  });
});
