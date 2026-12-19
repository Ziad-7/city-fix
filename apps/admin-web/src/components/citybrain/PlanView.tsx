'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Button, Card, CardHead, Notice, Tag, useToast } from '@/components/ui';
import type { Alternative, Explanation, Plan, RunResponse, Totals } from '@/domain/agent-types';
import { formatDecimal, formatNumber } from '@/lib/format';
import { agentErrorMessage, explainDeferral } from '@/services/agent';

export const ROLE_LABEL: Record<string, string> = {
  citybrain: 'CityBrain (المنسق)',
  cityops: 'CityOps (التشغيل)',
  citycycle: 'CityCycle (الجمع)',
  fixfirst: 'FixFirst (البلاغات)',
};

const REASON_LABEL: Record<string, string> = {
  capacity: 'الحمولة اتملت',
  exceeds_vehicle_capacity: 'أكبر من سعة عربية واحدة',
  solver_dropped: 'محرك المسارات سابه',
  missing_or_invalid_weight: 'وزن ناقص أو غلط',
  missing_coordinates: 'مكان ناقص',
  created_after_service_date: 'اتطلب بعد يوم الخدمة',
  candidate_limit: 'فوق حد الـ١٠٠ طلب',
};

const METRIC_LABEL: Record<keyof Totals, string> = {
  servedCount: 'طلبات هتتخدم',
  eligibleCount: 'طلبات متاحة',
  householdsServed: 'بيوت مختلفة',
  estimatedKg: 'كيلو تقديري',
  deferredCount: 'طلبات متأجلة',
  excludedCount: 'طلبات مستبعدة',
  oldestDeferredAgeDays: 'عمر أقدم طلب متأجل (يوم)',
  distanceMeters: 'مسافة تقديرية (كم، خط مستقيم)',
  vehiclesUsed: 'عربيات مستخدمة',
};

/** IDs are Latin text inside Arabic UI: isolate their direction so digits stay readable. */
export const Id = ({ children }: { children: string }) => (
  <bdi dir="ltr" style={{ fontFamily: 'monospace' }}>
    {children}
  </bdi>
);

const fmtMetric = (metric: string, v: unknown) => {
  if (v === null || v === undefined) return '—';
  if (metric === 'distanceMeters') return formatDecimal(Number(v) / 1000);
  if (typeof v === 'number') return Number.isInteger(v) ? formatNumber(v) : formatDecimal(v);
  return String(v);
};

export function SourceBadge({ run }: { run: RunResponse }) {
  const label =
    run.source === 'model'
      ? 'كل الأدوار اشتغلت بالنموذج'
      : run.source === 'mixed'
        ? 'مختلط: جزء بالنموذج وجزء بديل ثابت'
        : 'بديل ثابت بدون نموذج ذكاء اصطناعي';
  return (
    <Notice tone={run.source === 'model' ? 'ai' : 'gold'} icon="sparkles">
      {label}. الأرقام كلها محسوبة على السيرفر ومتراجعة، مش من النموذج.
    </Notice>
  );
}

export function RoleTimeline({ run }: { run: RunResponse }) {
  return (
    <Card>
      <CardHead title="مين اشتغل على الطلب" subtitle="الأدوار اللي شاركت فعلاً بالترتيب، ومصدر كل نتيجة" icon="users" />
      <ol style={{ margin: 0, paddingInlineStart: 20 }}>
        <li>
          {ROLE_LABEL.citybrain} — {run.agents[0]?.provenance === 'model' ? 'نموذج' : 'قاعدة ثابتة'}
        </li>
        {run.tasks.map((t) => (
          <li key={t.taskId} style={{ marginTop: 6 }}>
            {ROLE_LABEL[t.role] ?? t.role}
            {t.parentTaskId ? ' — جولة تصحيح' : ''} · الحالة: {t.status} · المصدر: {t.provenance === 'model' ? 'نموذج' : 'بديل ثابت'}
            {t.failureCode ? (
              <>
                {' '}
                · <Tag tone="danger">{t.failureCode}</Tag>
              </>
            ) : null}
            {t.evidenceRefs.length > 0 && (
              <div style={{ fontSize: 12, opacity: 0.75 }}>
                أدلة: {t.evidenceRefs.map((e) => <Id key={e}>{e}</Id>).reduce<React.ReactNode[]>((acc, el, i) => (i ? [...acc, '، ', el] : [el]), [])}
              </div>
            )}
          </li>
        ))}
      </ol>
    </Card>
  );
}

export function ComparisonTable({ plan }: { plan: Plan }) {
  const valid = plan.alternatives.filter((a) => a.status === 'valid');
  if (!plan.comparison.available) {
    return <Notice tone="gold">مقارنة السياستين مش متاحة: سياسة واحدة بس طلعت خطة صالحة.</Notice>;
  }
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="ftc-table" style={{ width: '100%' }}>
        <caption style={{ textAlign: 'start', padding: '4px 0' }}>
          مقارنة السياستين على نفس الطلبات ونفس العربيات
          {plan.comparison.noDifference ? ' — مفيش فرق: الاتنين بيخدموا نفس الطلبات' : ''}
        </caption>
        <thead>
          <tr>
            <th scope="col">المقياس</th>
            {valid.map((a) => (
              <th scope="col" key={a.policy}>
                {a.labelAr}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {plan.comparison.rows.map((row) => (
            <tr key={row.metric}>
              <th scope="row">{METRIC_LABEL[row.metric] ?? row.metric}</th>
              {valid.map((a) => (
                <td key={a.policy}>{fmtMetric(row.metric, row[a.policy])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ExplanationBox({ ex }: { ex: Explanation }) {
  return (
    <div style={{ marginTop: 6 }}>
      <p style={{ margin: 0 }}>{ex.textAr}</p>
      <details style={{ fontSize: 13, marginTop: 4 }}>
        <summary>مصدر الشرح</summary>
        <div>
          الدور: {ROLE_LABEL[ex.role] ?? ex.role} · النص: {ex.source === 'model' ? 'صياغة نموذج متراجعة' : 'قالب ثابت'}
          {ex.fallbackReason ? ` (${ex.fallbackReason})` : ''} · الوقت: <Id>{ex.generatedAt}</Id>
        </div>
        {ex.evidenceIds && (
          <div>
            الأدلة: {ex.evidenceIds.map((e) => <Id key={e}>{`${e} `}</Id>)}
          </div>
        )}
        {ex.facts && (
          <pre dir="ltr" style={{ whiteSpace: 'pre-wrap', fontSize: 12 }}>
            {JSON.stringify(ex.facts, null, 2)}
          </pre>
        )}
      </details>
    </div>
  );
}

export function AlternativeCard({ plan, alt }: { plan: Plan; alt: Alternative }) {
  const toast = useToast();
  const [explanations, setExplanations] = useState<Record<string, Explanation>>({});
  const explain = useMutation({
    mutationFn: (pickupId: string) => explainDeferral(plan.planId, alt.policy, pickupId),
    onSuccess: (ex, pickupId) => setExplanations((prev) => ({ ...prev, [pickupId]: ex })),
    onError: (e) => toast.error(agentErrorMessage(e)),
  });
  if (alt.status !== 'valid' || !alt.totals) {
    return (
      <Card>
        <CardHead title={alt.labelAr} />
        <Notice tone="danger">مفيش خطة صالحة للسياسة دي ({alt.reasonCode ?? alt.status}).</Notice>
      </Card>
    );
  }
  return (
    <Card>
      <CardHead
        title={alt.labelAr}
        subtitle={`${formatNumber(alt.totals.servedCount)} من ${formatNumber(alt.totals.eligibleCount)} طلب · ${formatDecimal(alt.totals.estimatedKg)} كيلو تقديري`}
        action={plan.recommendedPolicy === alt.policy ? <Tag tone="gold">الافتراضي</Tag> : undefined}
      />
      {(alt.routes ?? []).map((r) => (
        <div key={r.vehicleIndex} style={{ marginBottom: 8 }}>
          <strong>عربية {formatNumber(r.vehicleIndex + 1)}</strong> · {formatDecimal(r.loadKg)} كيلو · {formatDecimal(r.distanceMeters / 1000)} كم
          <ol style={{ margin: '4px 0', paddingInlineStart: 20 }}>
            {r.pickupIds.map((id) => (
              <li key={id}>
                <Id>{id}</Id>
              </li>
            ))}
          </ol>
        </div>
      ))}
      {(alt.deferred ?? []).length > 0 && (
        <>
          <h4 style={{ margin: '8px 0 4px' }}>متأجل</h4>
          <ul style={{ margin: 0, paddingInlineStart: 20 }}>
            {(alt.deferred ?? []).map((d) => (
              <li key={d.pickupId} style={{ marginBottom: 6 }}>
                <Id>{d.pickupId}</Id> · {REASON_LABEL[d.reason] ?? d.reason} · عمره {formatDecimal(d.ageDays)} يوم ·{' '}
                {formatDecimal(d.estimatedKg)} كيلو
                {d.historyNoteAr ? <div style={{ fontSize: 13 }}>{d.historyNoteAr}</div> : null}{' '}
                <Button size="sm" variant="ghost" loading={explain.isPending && explain.variables === d.pickupId} onClick={() => explain.mutate(d.pickupId)}>
                  ليه الطلب ده اتأجل؟
                </Button>
                {explanations[d.pickupId] && <ExplanationBox ex={explanations[d.pickupId]} />}
              </li>
            ))}
          </ul>
        </>
      )}
      <p style={{ fontSize: 12, opacity: 0.75, marginBottom: 0 }}>
        الاختيار بالترتيب الأول بأول (تقريبي) وبعدها OR-Tools بيرتب المسار. مش بنقول إنها أحسن خطة ممكنة.
        {alt.solverDroppedCount ? ` محرك المسارات ساب ${formatNumber(alt.solverDroppedCount)} طلب.` : ''}
      </p>
    </Card>
  );
}

export function RevisionDiff({ plan }: { plan: Plan }) {
  const rc = plan.revisionComparison;
  if (!rc) return null;
  return (
    <Card>
      <CardHead title={`مقارنة بالنسخة السابقة`} subtitle={`نسخة ${formatNumber(plan.revision)} مقابل نسخة ${formatNumber(plan.revision - 1)}`} icon="refresh" />
      {(rc.dataChanges.noLongerAvailable.length > 0 || rc.dataChanges.newlyEligible.length > 0) && (
        <Notice tone="gold">
          تغييرات من البيانات نفسها (مش من العربيات): مبقاش متاح{' '}
          {rc.dataChanges.noLongerAvailable.map((i) => <Id key={i}>{`${i} `}</Id>)}
          {rc.dataChanges.newlyEligible.length ? <> · جديد {rc.dataChanges.newlyEligible.map((i) => <Id key={i}>{`${i} `}</Id>)}</> : null}
        </Notice>
      )}
      <ul style={{ margin: 0, paddingInlineStart: 20 }}>
        {rc.byPolicy.map((p) => (
          <li key={p.policy}>
            {p.policy === 'oldest_first' ? 'الأقدم أولاً' : 'الأصغر حمولة أولاً'}: الطلبات {formatNumber(p.servedCount[0])} ← {formatNumber(p.servedCount[1])}، الكيلو{' '}
            {formatDecimal(p.estimatedKg[0])} ← {formatDecimal(p.estimatedKg[1])}
            {p.nowDeferred.length ? <> · اتأجل دلوقتي: {p.nowDeferred.map((i) => <Id key={i}>{`${i} `}</Id>)}</> : null}
          </li>
        ))}
      </ul>
    </Card>
  );
}
