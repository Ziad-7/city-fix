'use client';

import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Card, CardHead, EmptyState, ErrorState, Notice, PageHead, SelectField, Skeleton, TextArea, TextField, useToast } from '@/components/ui';
import { AlternativeCard, ComparisonTable, Id, RevisionDiff, RoleTimeline, SourceBadge } from '@/components/citybrain/PlanView';
import { AskPanel } from '@/components/citybrain/AskPanel';
import { PulsePanel } from '@/components/citybrain/PulsePanel';
import { ReportsPanel } from '@/components/citybrain/ReportsPanel';
import { RouteMapCard } from '@/components/citybrain/RouteMapCard';
import type { CreateRunBody, PolicyId, RunResponse, ScenarioResult } from '@/domain/agent-types';
import { formatDecimal, formatNumber } from '@/lib/format';
import { useSession } from '@/lib/session';
import {
  agentErrorMessage,
  approvePlan,
  createRun,
  dismissEvent,
  listEvents,
  newIdempotencyKey,
  rejectPlan,
  replan,
  runScenario,
  scanEvents,
} from '@/services/agent';

// Synthetic demo defaults, labelled as such in the UI (scripts/seed_agent_demo.py).
const DEMO_DISTRICT = 'مدينة نصر ثان (بيانات تجريبية)';
const DEMO_DEPOT = { lat: '30.0561', lng: '31.3301' };
const DEMO_GOAL = 'خطط لجمع طلبات إعادة التدوير في مدينة نصر باستخدام عربيتين، حمولة كل عربية ١٠٠ كيلو.';

const tomorrow = () => {
  const d = new Date(Date.now() + 24 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
};

const num = (v: string): number | undefined => {
  const n = Number(v.replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d))));
  return v.trim() && Number.isFinite(n) ? n : undefined;
};

const TABS = [
  { id: 'plan', label: 'خطة الجمع' },
  { id: 'pulse', label: 'CityPulse' },
  { id: 'reports', label: 'تقارير الإدارة' },
  { id: 'ask', label: 'دليل الحي' },
  { id: 'events', label: 'التنبيهات' },
] as const;
type TabId = (typeof TABS)[number]['id'];

const FIELD_LABEL: Record<string, string> = {
  vehicleCount: 'عدد العربيات',
  capacityKg: 'حمولة العربية بالكيلو',
  serviceDate: 'يوم الخدمة',
  district: 'الحي',
};

export default function CityBrainPage() {
  const session = useSession();
  const [tab, setTab] = useState<TabId>('plan');
  useEffect(() => {
    document.title = 'CityFix — CityBrain';
  }, []);
  if (session && session.role !== 'admin') {
    return (
      <main>
        <ErrorState variant="forbidden" message="CityBrain متاح للمسؤول بس." />
      </main>
    );
  }
  return (
    <main>
      <PageHead
        title="CityBrain"
        subtitle="خطط الجمع، توقعات الأسبوع الجاي، تقارير الإدارة، ودليل الحي في مكان واحد."
      />
      <div role="tablist" aria-label="أقسام CityBrain" style={{ display: 'flex', gap: 8, margin: '12px 0', flexWrap: 'wrap' }}>
        {TABS.map((t) => (
          <Button key={t.id} role="tab" aria-selected={tab === t.id} size="sm" variant={tab === t.id ? 'primary' : 'secondary'} onClick={() => setTab(t.id)}>
            {t.label}
          </Button>
        ))}
      </div>
      {/* The planner stays mounted so a draft plan survives a look at another tab. */}
      <div hidden={tab !== 'plan'}>
        <Planner />
      </div>
      {tab === 'pulse' && <PulsePanel />}
      {tab === 'reports' && <ReportsPanel />}
      {tab === 'ask' && <AskPanel />}
      {tab === 'events' && <EventsInbox />}
    </main>
  );
}

function Planner() {
  const toast = useToast();
  const [goal, setGoal] = useState(DEMO_GOAL);
  const [district, setDistrict] = useState(DEMO_DISTRICT);
  const [serviceDate, setServiceDate] = useState(tomorrow());
  const [vehicles, setVehicles] = useState('');
  const [capacity, setCapacity] = useState('');
  const [lat, setLat] = useState(DEMO_DEPOT.lat);
  const [lng, setLng] = useState(DEMO_DEPOT.lng);
  const [run, setRun] = useState<RunResponse | null>(null);
  const [lastBody, setLastBody] = useState<CreateRunBody | null>(null);
  const [mode, setMode] = useState<'create' | 'replan'>('create');
  const [changeGoal, setChangeGoal] = useState('عربية عطلت، خلّيها واحدة بنفس الحمولة');
  const [policy, setPolicy] = useState<PolicyId>('oldest_first');
  const [scenario, setScenario] = useState<ScenarioResult | null>(null);
  // One key per user action: a retry of the same action reuses it, a new action gets a new one.
  const keyRef = useRef<string>(newIdempotencyKey());
  const approveKey = useRef<string>(newIdempotencyKey());

  const plan = run?.plan ?? null;
  // Drafts expire after 15 minutes on the server; re-render every 30 s so the button state follows.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);

  const submit = useMutation({
    mutationFn: async ({ body, kind }: { body: CreateRunBody; kind: 'create' | 'replan' }) => {
      if (kind === 'replan' && plan) {
        const { goal: g, constraints, confirmInterpreted, capacityScope } = body;
        return replan(plan.planId, { goal: g, constraints, confirmInterpreted, capacityScope }, keyRef.current);
      }
      return createRun(body, keyRef.current);
    },
    onSuccess: (data, vars) => {
      keyRef.current = newIdempotencyKey();
      setLastBody(vars.body);
      setMode(vars.kind);
      if (data.plan || vars.kind === 'create' || data.status !== 'needs_input') setRun((prev) => (data.plan || !prev ? data : { ...prev, ...data, plan: prev.plan }));
      else setRun((prev) => (prev ? { ...data, plan: prev.plan } : data));
      if (data.plan) {
        setPolicy(data.plan.recommendedPolicy);
        setScenario(null);
        approveKey.current = newIdempotencyKey();
      }
    },
    onError: (e) => toast.error(agentErrorMessage(e)),
  });

  const formBody = (): CreateRunBody => {
    const constraints: CreateRunBody['constraints'] = {};
    const v = num(vehicles);
    const c = num(capacity);
    if (v !== undefined) constraints.vehicleCount = v;
    if (c !== undefined) constraints.capacityKg = c;
    const la = num(lat);
    const ln = num(lng);
    if (la !== undefined && ln !== undefined) constraints.depot = { lat: la, lng: ln };
    return { goal: goal.trim(), district: district.trim() || undefined, serviceDate, constraints };
  };

  const approve = useMutation({
    mutationFn: () => approvePlan(plan!, policy, approveKey.current),
    onSuccess: (res) => {
      toast.success('اتسجل اعتماد الخطة. مفيش عربيات اتحركت ولا طلبات اتغيرت.');
      setRun((prev) => (prev && prev.plan ? { ...prev, plan: { ...prev.plan, ...res.plan } } : prev));
    },
    onError: (e) => toast.error(agentErrorMessage(e)),
  });
  const reject = useMutation({
    mutationFn: () => rejectPlan(plan!),
    onSuccess: (res) => setRun((prev) => (prev && prev.plan ? { ...prev, plan: { ...prev.plan, ...res.plan } } : prev)),
    onError: (e) => toast.error(agentErrorMessage(e)),
  });
  const whatIf = useMutation({
    mutationFn: (change: { vehicleCount?: number; policy?: PolicyId }) => runScenario(plan!.planId, change),
    onSuccess: setScenario,
    onError: (e) => toast.error(agentErrorMessage(e)),
  });

  const needs = run?.status === 'needs_input' ? run : null;
  const draft = plan?.approvalStatus === 'draft';
  const expired = plan ? Date.parse(plan.expiresAt) < now : false;

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <Card>
        <CardHead title="اطلب خطة جمع" subtitle="اكتب الهدف بالعامية. القيم في الخانات هي اللي بتتعتمد، والمفهوم من الكلام بيتعرض عليك تأكده." icon="sparkles" />
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit.mutate({ body: formBody(), kind: 'create' });
          }}
          style={{ display: 'grid', gap: 10 }}
        >
          <TextArea id="cb-goal" label="الهدف" value={goal} onChange={setGoal} rows={3} maxLength={500} />
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
            <TextField id="cb-district" label="الحي" value={district} onChange={setDistrict} help="بيانات تجريبية في العرض" />
            <TextField id="cb-date" label="يوم الخدمة" type="date" value={serviceDate} onChange={setServiceDate} dir="ltr" />
            <TextField id="cb-vehicles" label="عدد العربيات (اختياري)" value={vehicles} onChange={setVehicles} dir="ltr" placeholder="من الهدف" />
            <TextField id="cb-capacity" label="حمولة العربية بالكيلو (اختياري)" value={capacity} onChange={setCapacity} dir="ltr" placeholder="من الهدف" />
            <TextField id="cb-lat" label="المخزن: خط العرض" value={lat} onChange={setLat} dir="ltr" help="موقع تجريبي" />
            <TextField id="cb-lng" label="المخزن: خط الطول" value={lng} onChange={setLng} dir="ltr" />
          </div>
          <div>
            <Button type="submit" loading={submit.isPending && submit.variables?.kind === 'create'} icon="sparkles">
              اعمل الخطة
            </Button>
          </div>
        </form>
      </Card>

      {submit.isPending && <Skeleton variant="block" height={160} />}

      {needs && lastBody && (
        <Card>
          <CardHead title="محتاجين توضيح قبل ما نخطط" subtitle="مفيش أي حساب للمسارات اتعمل لحد ما ترد" icon="info" />
          {needs.reasonCode === 'confirm_interpreted' && needs.modelSuggested && (
            <>
              <p>النموذج قرأ القيم دي من كلامك. راجعها قبل ما تتحسب:</p>
              <ul data-testid="model-suggested">
                {Object.entries(needs.modelSuggested).map(([k, s]) => (
                  <li key={k}>
                    {FIELD_LABEL[k] ?? k}: <strong>{formatDecimal(s.value)}</strong> من «{s.quote}»
                  </li>
                ))}
                {Object.entries(needs.interpreted ?? {}).map(([k, v]) => (
                  <li key={k}>
                    {FIELD_LABEL[k] ?? k}: <Id>{String(v)}</Id>
                  </li>
                ))}
              </ul>
              <Button
                loading={submit.isPending}
                onClick={() => {
                  const read = Object.fromEntries(Object.entries(needs.modelSuggested ?? {}).map(([k, s]) => [k, s.value]));
                  submit.mutate({ body: { ...lastBody, constraints: { ...lastBody.constraints, ...read }, confirmInterpreted: true }, kind: mode });
                }}
              >
                أيوه، استخدم القيم دي
              </Button>
            </>
          )}
          {needs.reasonCode === 'confirm_interpreted' && needs.interpreted && !needs.modelSuggested && (
            <>
              <p>فهمت من كلامك القيم دي. تأكدها؟</p>
              <ul>
                {Object.entries(needs.interpreted).map(([k, v]) => (
                  <li key={k}>
                    {FIELD_LABEL[k] ?? k}: <Id>{String(v)}</Id>
                  </li>
                ))}
              </ul>
              <Button onClick={() => submit.mutate({ body: { ...lastBody, confirmInterpreted: true }, kind: mode })} loading={submit.isPending}>
                أيوه، أكّد
              </Button>
            </>
          )}
          {(needs.questions ?? []).map((q) => (
            <div key={q.field} style={{ marginBottom: 8 }}>
              <p style={{ margin: '4px 0' }}>{q.questionAr}</p>
              {q.field === 'capacityScope' && (
                <div style={{ display: 'flex', gap: 8 }}>
                  <Button size="sm" onClick={() => submit.mutate({ body: { ...lastBody, capacityScope: 'per_vehicle', confirmInterpreted: true }, kind: mode })}>
                    حمولة كل عربية
                  </Button>
                  <Button size="sm" variant="secondary" onClick={() => submit.mutate({ body: { ...lastBody, capacityScope: 'total', confirmInterpreted: true }, kind: mode })}>
                    إجمالي العربيات
                  </Button>
                </div>
              )}
            </div>
          ))}
          {(needs.conflicts ?? []).length > 0 && <Notice tone="gold">في تعارض بين الخانات والكلام. عدّل الخانة أو الهدف وابعت تاني؛ مش هنغيّر قيمة من نفسنا.</Notice>}
          {needs.missingFields.length > 0 && <Notice tone="gold">ناقص: {needs.missingFields.join('، ')}</Notice>}
          {needs.reasonCode === 'unsupported_district' && <Notice tone="danger">الحي ده مش من الأحياء المسموح بيها.</Notice>}
          {needs.reasonCode === 'fleet_increase_forbidden' && <Notice tone="danger">طلبت ما نزودش العربيات، فمش هنعمل خطة بعدد أكبر.</Notice>}
          {needs.reasonCode === 'mixed_scope' && <Notice tone="gold">الطلب فيه بلاغ مشكلة وخطة جمع مع بعض. ابعت كل واحد لوحده.</Notice>}
        </Card>
      )}

      {run?.status === 'failed' && <ErrorState title="ماقدرناش نعمل خطة صالحة" message={`السبب: ${run.reasonCode ?? 'غير معروف'}. مفيش مسارات اتخترعت.`} />}

      {run && run.findings && (
        <Card>
          <CardHead title="نتيجة CityOps" />
          <pre dir="ltr" style={{ whiteSpace: 'pre-wrap', fontSize: 12 }}>
            {JSON.stringify(run.findings, null, 2)}
          </pre>
        </Card>
      )}

      {run && plan && (
        <>
          <SourceBadge run={run} />
          <Card>
            <CardHead
              title={`خطة ${plan.district}`}
              subtitle={
                <>
                  نسخة {formatNumber(plan.revision)} · {formatNumber(plan.constraints.vehicleCount)} عربية × {formatDecimal(plan.constraints.capacityKg)} كيلو · يوم{' '}
                  <Id>{plan.serviceDate}</Id> · الحالة: {plan.approvalStatus}
                  {expired && draft ? ' (انتهت صلاحيتها، اعمل خطة جديدة)' : ''}
                </>
              }
            />
            <p style={{ margin: 0 }}>{plan.summaryAr}</p>
            {plan.snapshot.excluded.length > 0 && (
              <p style={{ fontSize: 13 }}>
                مستبعد من الحساب: {plan.snapshot.excluded.map((x) => <Id key={x.pickupId}>{`${x.pickupId} `}</Id>)}
              </p>
            )}
            {plan.snapshot.omittedCount > 0 && <Notice tone="gold">في {formatNumber(plan.snapshot.omittedCount)} طلب فوق حد الـ١٠٠ ومش داخلين الخطة.</Notice>}
          </Card>
          <RevisionDiff plan={plan} />
          <RouteMapCard key={plan.planId} plan={plan} />
          <ComparisonTable plan={plan} />
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 16 }}>
            {plan.alternatives.map((a) => (
              <AlternativeCard key={a.policy} plan={plan} alt={a} />
            ))}
          </div>
          <RoleTimeline run={run} />

          <Card>
            <CardHead title="لو حصل كذا؟ (محاكاة)" subtitle="على نفس البيانات المجمدة. المحاكاة مش بتتعتمد ومش بتغيّر الخطة الحالية." icon="refresh" />
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {plan.constraints.vehicleCount > 1 && (
                <Button size="sm" variant="secondary" loading={whatIf.isPending} onClick={() => whatIf.mutate({ vehicleCount: plan.constraints.vehicleCount - 1 })}>
                  لو عربية خرجت من الخدمة
                </Button>
              )}
              <Button size="sm" variant="secondary" loading={whatIf.isPending} onClick={() => whatIf.mutate({ vehicleCount: plan.constraints.vehicleCount + 1 })}>
                لو عربية زيادة
              </Button>
            </div>
            {scenario && (
              <div style={{ marginTop: 10 }}>
                <Notice tone="gold">محاكاة: {scenario.note}</Notice>
                <ul style={{ paddingInlineStart: 20 }}>
                  {scenario.effects.map((e) => (
                    <li key={e.policy}>
                      {e.policy === 'oldest_first' ? 'الأقدم أولاً' : 'الأصغر حمولة أولاً'}: الطلبات {formatNumber(e.servedCount[0])} ← {formatNumber(e.servedCount[1])}، الكيلو{' '}
                      {formatDecimal(e.estimatedKg[0])} ← {formatDecimal(e.estimatedKg[1])}
                      {e.unchanged ? ' · مفيش تغيير' : <> · اتغير: {e.changedPickupIds.map((i) => <Id key={i}>{`${i} `}</Id>)}</>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>

          {draft && (
            <Card>
              <CardHead title="تعديل الخطة ببيانات جديدة" subtitle="بيعمل نسخة جديدة من البيانات الحالية، والنسخة القديمة بتتلغي" icon="refresh" />
              <TextField id="cb-change" label="إيه اللي اتغير؟" value={changeGoal} onChange={setChangeGoal} />
              <div style={{ marginTop: 8 }}>
                <Button
                  variant="secondary"
                  loading={submit.isPending && submit.variables?.kind === 'replan'}
                  onClick={() => submit.mutate({ body: { goal: changeGoal, constraints: {} }, kind: 'replan' })}
                >
                  جهّز للمراجعة
                </Button>
              </div>
            </Card>
          )}

          {draft && (
            <Card>
              <CardHead title="اعتماد الخطة" />
              <Notice tone="gold">الاعتماد بيسجّل إنك قبلت الاقتراح بس. مفيش جامعين بيتعينوا ولا عربيات بتتحرك ولا رسائل بتتبعت.</Notice>
              <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap', marginTop: 8 }}>
                <SelectField
                  id="cb-policy"
                  label="السياسة"
                  value={policy}
                  onChange={(v) => setPolicy(v as PolicyId)}
                  options={plan.alternatives.filter((a) => a.status === 'valid').map((a) => ({ value: a.policy, label: a.labelAr }))}
                />
                <Button onClick={() => approve.mutate()} loading={approve.isPending} disabled={approve.isPending || expired}>
                  اعتمد الخطة
                </Button>
                <Button variant="ghost" onClick={() => reject.mutate()} loading={reject.isPending} disabled={reject.isPending}>
                  ارفض
                </Button>
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}

function EventsInbox() {
  const toast = useToast();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ['agent-events'], queryFn: listEvents });
  const scan = useMutation({
    mutationFn: scanEvents,
    onSuccess: (r) => {
      toast.success(`فحص: ${formatNumber(r.created.length)} جديد، ${formatNumber(r.suppressed)} مكرر اتجاهل، ${formatNumber(r.resolved.length)} اتقفل`);
      qc.invalidateQueries({ queryKey: ['agent-events'] });
    },
    onError: (e) => toast.error(agentErrorMessage(e)),
  });
  const dismiss = useMutation({
    mutationFn: dismissEvent,
    onSettled: () => qc.invalidateQueries({ queryKey: ['agent-events'] }),
    onError: (e) => toast.error(agentErrorMessage(e)),
  });
  return (
    <Card>
      <CardHead
        title="تنبيهات تلقائية"
        subtitle="أوامر شغل متأخرة اتلقطت من غير ما حد يسأل. التنبيه استشاري ومفيش أي تغيير تلقائي."
        icon="bell"
        action={
          <Button size="sm" onClick={() => scan.mutate()} loading={scan.isPending}>
            فحص الآن
          </Button>
        }
      />
      {q.isLoading && <Skeleton variant="block" height={120} />}
      {q.isError && <ErrorState onRetry={() => q.refetch()} />}
      {q.data && q.data.length === 0 && <EmptyState title="مفيش تنبيهات مفتوحة" />}
      <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'grid', gap: 10 }}>
        {(q.data ?? []).map((e) => (
          <li key={e.eventId} style={{ borderBottom: '1px solid var(--ftc-line, #ddd)', paddingBottom: 8 }}>
            <strong>{e.advisory?.titleAr}</strong> {e.synthetic ? '(تجريبي)' : ''}
            <p style={{ margin: '4px 0' }}>{e.advisory?.textAr}</p>
            <div style={{ fontSize: 13 }}>
              المصدر: أمر الشغل <Id>{e.evidence.workOrderId}</Id> · البلاغ <Id>{e.evidence.incidentId}</Id> · متأخر {formatNumber(e.evidence.hoursLate)} ساعة
            </div>
            <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
              <Button size="sm" variant="secondary" href={`/work-orders`}>
                افتح أوامر الشغل
              </Button>
              <Button size="sm" variant="ghost" onClick={() => dismiss.mutate(e.eventId)} loading={dismiss.isPending && dismiss.variables === e.eventId}>
                تجاهل
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}
