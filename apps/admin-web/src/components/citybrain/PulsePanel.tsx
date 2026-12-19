'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Card, CardHead, EmptyState, ErrorState, KpiCard, Notice, SelectField, Skeleton, Tag } from '@/components/ui';
import type { CityPulse, DueRisk, SeriesForecast } from '@/domain/agent-types';
import { dual, formatDecimal, formatNumber, formatWhen } from '@/lib/format';
import { getCityPulse } from '@/services/agent';

const SERIES = '#257de0';
const LEVEL: Record<DueRisk['level'], string> = { high: 'عالي', medium: 'متوسط', low: 'قليل' };
const BASIS: Record<DueRisk['basis'], string> = {
  category: 'من مدة حل بلاغات من نفس النوع',
  department: 'من مدة حل بلاغات نفس الجهة',
  all: 'من مدة حل كل البلاغات',
  rule: 'قاعدة الوقت المتبقي (مفيش بيانات حل كفاية)',
};

const hoursText = (h: number) =>
  h < 48
    ? dual(Math.max(1, Math.round(h)), 'ساعة', 'ساعتين', (n) => `${n} ساعات`, (n) => `${n} ساعة`)
    : dual(Math.round(h / 24), 'يوم', 'يومين', (n) => `${n} أيام`, (n) => `${n} يوم`);

const reportsText = (n: number) => dual(n, 'بلاغ', 'بلاغين', (k) => `${k} بلاغات`, (k) => `${formatNumber(k)} بلاغ`);

/** Weekly counts as bars, then next week's expected value with its 80% range. Time runs right to left, like the page. */
function VolumeChart({ series }: { series: SeriesForecast }) {
  const [active, setActive] = useState<number | null>(null);
  const weeks = series.history.length;
  const hasForecast = series.status === 'ok' && series.expected !== null && series.low !== null && series.high !== null;
  const slots = weeks + (hasForecast ? 1 : 0);
  const max = Math.max(4, ...series.history, hasForecast ? series.high! : 0);
  const W = 640;
  const H = 200;
  const base = H - 28;
  const top = 18;
  const step = W / slots;
  const bar = Math.min(24, step - 8);
  const y = (v: number) => base - (v / max) * (base - top);
  const cx = (i: number) => W - step * (i + 0.5);
  const label = (i: number) => (i === weeks ? 'الأسبوع الجاي' : i === weeks - 1 ? 'آخر ٧ أيام' : `من ${formatNumber(weeks - 1 - i)} أسبوع`);
  const value = (i: number) =>
    i === weeks ? `متوقع ${formatDecimal(series.expected!)} (من ${formatNumber(series.low!)} لـ ${formatNumber(series.high!)})` : reportsText(series.history[i]);
  const tip = active !== null ? `${label(active)}: ${value(active)}` : 'حرّك الماوس على أي أسبوع عشان تشوف رقمه';
  const ticks = [0, Math.round(max / 2), max];

  return (
    <div>
      <p aria-live="polite" style={{ margin: '0 0 6px', fontSize: 14, color: 'var(--ftc-ink-muted)' }}>
        {tip}
      </p>
      <svg viewBox={`-34 0 ${W + 34} ${H}`} role="img" aria-label="عدد البلاغات الجديدة كل أسبوع وتوقع الأسبوع الجاي" style={{ width: '100%', height: 'auto', display: 'block' }}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={0} x2={W} y1={y(t)} y2={y(t)} stroke="var(--ftc-line)" strokeWidth={1} />
            <text x={-8} y={y(t) + 4} textAnchor="end" fontSize={12} fill="var(--ftc-ink-muted)" direction="ltr">
              {formatNumber(t)}
            </text>
          </g>
        ))}
        {series.history.map((v, i) => {
          const h = base - y(v);
          const x = cx(i) - bar / 2;
          const r = Math.min(4, h);
          return h > 0 ? (
            <path
              key={i}
              d={`M${x},${base} V${base - h + r} Q${x},${base - h} ${x + r},${base - h} H${x + bar - r} Q${x + bar},${base - h} ${x + bar},${base - h + r} V${base} Z`}
              fill={SERIES}
              opacity={active === null || active === i ? 1 : 0.45}
            />
          ) : null;
        })}
        {hasForecast && (
          <g>
            <rect
              x={cx(weeks) - bar / 2}
              width={bar}
              y={y(series.high!)}
              height={Math.max(2, y(series.low!) - y(series.high!))}
              rx={4}
              fill={SERIES}
              fillOpacity={0.18}
              stroke={SERIES}
              strokeDasharray="4 3"
              strokeWidth={1.5}
            />
            <line x1={cx(weeks) - bar / 2 - 4} x2={cx(weeks) + bar / 2 + 4} y1={y(series.expected!)} y2={y(series.expected!)} stroke={SERIES} strokeWidth={3} />
          </g>
        )}
        {Array.from({ length: slots }, (_, i) => (
          <g key={i}>
            {(i === weeks || i === weeks - 1 || i === 0) && (
              <text x={cx(i)} y={H - 8} textAnchor="middle" fontSize={12} fill="var(--ftc-ink-muted)">
                {i === weeks ? 'الجاي' : i === weeks - 1 ? 'آخر ٧ أيام' : 'الأقدم'}
              </text>
            )}
            <rect
              x={cx(i) - step / 2}
              y={0}
              width={step}
              height={base}
              fill="transparent"
              tabIndex={0}
              aria-label={`${label(i)}: ${value(i)}`}
              onMouseEnter={() => setActive(i)}
              onMouseLeave={() => setActive(null)}
              onFocus={() => setActive(i)}
              onBlur={() => setActive(null)}
            />
          </g>
        ))}
      </svg>
      <details style={{ fontSize: 14, marginTop: 6 }}>
        <summary>اعرض الأرقام كجدول</summary>
        <table className="ftc-table" style={{ width: '100%' }}>
          <thead>
            <tr>
              <th scope="col">الأسبوع</th>
              <th scope="col">البلاغات</th>
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: slots }, (_, i) => (
              <tr key={i}>
                <th scope="row">{label(i)}</th>
                <td>{value(i)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

function VolumeCard({ pulse }: { pulse: CityPulse }) {
  const [pick, setPick] = useState('total');
  const { total, categories } = pulse.volume;
  const series = pick === 'total' ? total : (categories.find((c) => c.categoryId === pick) ?? total);
  const above = categories.filter((c) => c.aboveExpected);
  return (
    <Card>
      <CardHead title="البلاغات الجديدة" subtitle="آخر الأسابيع وتوقع الأسبوع الجاي" icon="calendar" />
      <SelectField
        id="pulse-category"
        label="النوع"
        value={pick}
        onChange={setPick}
        options={[{ value: 'total', label: 'كل الأنواع' }, ...categories.map((c) => ({ value: c.categoryId, label: c.labelAr }))]}
      />
      {above.length > 0 && (
        <Notice tone="gold" className="mt-3">
          أعلى من المتوقع في آخر ٧ أيام: {above.map((c) => c.labelAr).join('، ')}
        </Notice>
      )}
      <div style={{ marginTop: 12 }}>
        {series.history.length === 0 ? (
          <EmptyState title="مفيش أسابيع كاملة لسه" message="الرسم هيظهر بعد أول أسبوع بيانات." />
        ) : (
          <VolumeChart series={series} />
        )}
      </div>
      {series.status === 'insufficient_data' ? (
        <Notice tone="gold" className="mt-3">
          مفيش توقع: عندنا {dual(series.weeks, 'أسبوع واحد', 'أسبوعين', (n) => `${n} أسابيع`, (n) => `${n} أسبوع`)} بس، والحد الأدنى ٤ أسابيع.
        </Notice>
      ) : (
        series.backtest && (
          <p style={{ fontSize: 13, color: 'var(--ftc-ink-muted)', margin: '10px 0 0' }}>
            الطريقة: {series.method === 'moving_mean_4w' ? 'متوسط آخر ٤ أسابيع' : 'نفس رقم آخر أسبوع'}. جربناها على {formatNumber(series.backtest.n)} أسابيع فاتت: متوسط الغلط{' '}
            {formatDecimal(series.backtest.mae)} بلاغ، والرقم الحقيقي وقع جوه المدى {formatNumber(series.backtest.rangeCovered)} من {formatNumber(series.backtest.n)} مرات.
          </p>
        )
      )}
    </Card>
  );
}

export function PulsePanel() {
  const q = useQuery({ queryKey: ['citypulse'], queryFn: getCityPulse });
  if (q.isLoading) return <Skeleton variant="block" height={320} />;
  if (q.isError || !q.data) return <ErrorState onRetry={() => q.refetch()} />;
  const p = q.data;
  const growing = p.hotspots.filter((h) => h.growing).length;
  const total = p.volume.total;
  return (
    <div style={{ display: 'grid', gap: 16 }} data-testid="citypulse">
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: 12 }}>
        <KpiCard label="متوقع الأسبوع الجاي" value={total.status === 'ok' ? `${formatNumber(total.low!)}–${formatNumber(total.high!)} بلاغ` : 'بيانات مش كفاية'} />
        <KpiCard label="احتمال تأخير عالي" value={reportsText(p.sla.byLevel.high ?? 0)} />
        <KpiCard label="أماكن البلاغات فيها بتزيد" value={formatNumber(growing)} />
        <KpiCard label={`صناديق هتتملي خلال ${formatNumber(p.horizonHours)} ساعة`} value={formatNumber(p.bins.fillingSoon.length)} />
      </div>

      {p.syntheticReports > 0 && (
        <Notice tone="gold">الأسابيع القديمة فيها {reportsText(p.syntheticReports)} بيانات تجريبية، فالتوقعات ونسب التأخير هنا للعرض بس.</Notice>
      )}

      <VolumeCard pulse={p} />

      <Card>
        <CardHead title="بلاغات ممكن تتأخر" subtitle={`${reportsText(p.sla.openNotLate)} مفتوحة ولسه في ميعادها، الأخطر الأول`} icon="clock" />
        {p.sla.items.length === 0 ? (
          <EmptyState title="مفيش بلاغات مفتوحة في ميعادها" />
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="ftc-table" style={{ width: '100%' }}>
              <thead>
                <tr>
                  <th scope="col">البلاغ</th>
                  <th scope="col">النوع</th>
                  <th scope="col">فاضل على الميعاد</th>
                  <th scope="col">الاحتمال</th>
                  <th scope="col">على أساس</th>
                </tr>
              </thead>
              <tbody>
                {p.sla.items.slice(0, 10).map((i) => (
                  <tr key={i.incidentId}>
                    <th scope="row">
                      <Link href={`/incidents/${encodeURIComponent(i.incidentId)}`}>
                        <bdi dir="ltr">{i.incidentId}</bdi>
                      </Link>
                    </th>
                    <td>{i.labelAr}</td>
                    <td>{hoursText(i.hoursLeft)}</td>
                    <td>
                      <Tag tone={i.level === 'high' ? 'danger' : i.level === 'medium' ? 'gold' : 'muted'}>{LEVEL[i.level]}</Tag>
                      {/* A few dozen past cases cannot support a claim of near certainty. */}
                      {i.chanceLate === null ? '' : i.chanceLate >= 0.95 ? ' أكتر من 95%' : i.chanceLate < 0.05 ? ' أقل من 5%' : ` ${Math.round(i.chanceLate * 100)}%`}
                    </td>
                    <td>
                      {BASIS[i.basis]}
                      {i.resolvedSamples ? ` (${formatNumber(i.resolvedSamples)})` : ''}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 16 }}>
        <Card>
          <CardHead title="أماكن بتتكرر فيها البلاغات" subtitle="نفس النوع في دايرة ٢٥٠ متر خلال أسبوعين" icon="pin" />
          {p.hotspots.length === 0 ? (
            <EmptyState title="مفيش أماكن متكررة دلوقتي" />
          ) : (
            <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 10 }}>
              {p.hotspots.map((h) => (
                <li key={h.incidentIds.join()}>
                  <strong>{h.labelAr}</strong> {h.growing && <Tag tone="danger">بيزيد</Tag>}
                  <div style={{ fontSize: 14 }}>
                    آخر ٧ أيام: {formatNumber(h.thisWeek)} · الأسبوع اللي قبله: {formatNumber(h.weekBefore)}
                  </div>
                  <div style={{ fontSize: 13 }}>
                    {h.incidentIds.slice(0, 5).map((id) => (
                      <Link key={id} href={`/incidents/${encodeURIComponent(id)}`} style={{ marginInlineEnd: 8 }}>
                        <bdi dir="ltr">{id}</bdi>
                      </Link>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card>
          <CardHead title="صناديق قربت تتملي" subtitle={`${formatNumber(p.bins.withForecast)} من ${formatNumber(p.bins.total)} صندوق عنده قراءات كفاية للتوقع`} icon="trash" />
          {p.bins.fillingSoon.length === 0 ? (
            <EmptyState title="مفيش صندوق متوقع يتملي قريب" />
          ) : (
            <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 8 }}>
              {p.bins.fillingSoon.map((b) => (
                <li key={b.binId}>
                  <strong>{b.name}</strong> {b.isSimulated && <Tag tone="gold">محاكاة</Tag>}
                  <div style={{ fontSize: 14 }}>
                    مليان {formatNumber(b.currentFillPct)}% · متوقع يتملي خلال {hoursText(b.hoursToFull)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <p style={{ fontSize: 13, color: 'var(--ftc-ink-muted)', margin: 0 }}>
        توقعات إحصائية من البيانات المسجلة، مش من نموذج لغوي. مش بتعيّن حد ولا بتقفل بلاغ. اتحسبت {formatWhen(p.generatedAt)}.
      </p>
    </div>
  );
}
