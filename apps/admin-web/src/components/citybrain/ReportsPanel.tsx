'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Card, CardHead, EmptyState, ErrorState, Notice, SelectField, Skeleton, useToast } from '@/components/ui';
import type { ManagementReport, ReportPeriod } from '@/domain/agent-types';
import { formatNumber, formatWhen } from '@/lib/format';
import { agentErrorMessage, createReport, getReport, listReports } from '@/services/agent';

const PERIODS: { value: ReportPeriod; label: string }[] = [
  { value: 'day', label: 'آخر ٢٤ ساعة' },
  { value: 'week', label: 'آخر ٧ أيام' },
  { value: 'month', label: 'آخر ٣٠ يوم' },
];

const asText = (r: ManagementReport) =>
  [
    `تقرير CityFix — ${r.periodLabelAr}`,
    (r.syntheticReports ?? 0) > 0 ? 'تنبيه: التوقعات محسوبة على تاريخ فيه بيانات تجريبية، للعرض بس.' : '',
    ...r.sections.map((s) => `${s.titleAr}\n${s.textAr}`),
    r.attention.length ? `بلاغات عدّت ميعادها\n${r.attention.map((a) => `- ${a.incidentId}: ${a.titleAr} (متأخر ${a.hoursLate} ساعة)`).join('\n')}` : '',
  ]
    .filter(Boolean)
    .join('\n\n');

function ReportView({ report }: { report: ManagementReport }) {
  const toast = useToast();
  return (
    <Card>
      <CardHead
        title={`تقرير ${report.periodLabelAr}`}
        subtitle={`اتعمل ${formatWhen(report.generatedAt)}`}
        icon="sparkles"
        action={
          <Button
            size="sm"
            variant="secondary"
            onClick={() =>
              navigator.clipboard.writeText(asText(report)).then(
                () => toast.success('التقرير اتنسخ.'),
                () => toast.error('المتصفح منع النسخ. حدد النص وانسخه.'),
              )
            }
          >
            انسخ التقرير
          </Button>
        }
      />
      <div data-testid="report-source">
        <Notice tone={report.source === 'model' ? 'ai' : 'gold'} icon="sparkles">
          {report.source === 'model'
            ? 'الصياغة من النموذج، وكل رقم محطوط من قاعدة البيانات بعد مراجعة تلقائية.'
            : 'الصياغة من قالب ثابت لأن رد النموذج مكانش متاح أو معداش المراجعة. الأرقام من قاعدة البيانات.'}
        </Notice>
      </div>
      {(report.syntheticReports ?? 0) > 0 && (
        <Notice tone="gold" className="mt-3">
          التوقعات في التقرير ده محسوبة على تاريخ فيه بيانات تجريبية، فهي للعرض بس.
        </Notice>
      )}
      {report.sections.map((s) => (
        <section key={s.id} style={{ marginTop: 14 }}>
          <h3 style={{ margin: '0 0 4px', fontSize: 17 }}>{s.titleAr}</h3>
          <p style={{ margin: 0, lineHeight: 1.9 }}>{s.textAr}</p>
        </section>
      ))}
      {report.attention.length > 0 && (
        <section style={{ marginTop: 14 }}>
          <h3 style={{ margin: '0 0 4px', fontSize: 17 }}>بلاغات عدّت ميعادها</h3>
          <ul style={{ margin: 0, paddingInlineStart: 20 }}>
            {report.attention.map((a) => (
              <li key={a.incidentId}>
                <Link href={`/incidents/${encodeURIComponent(a.incidentId)}`}>{a.titleAr}</Link>
                {a.departmentAr ? ` · ${a.departmentAr}` : ''} · متأخر {formatNumber(a.hoursLate)} ساعة
              </li>
            ))}
          </ul>
        </section>
      )}
      <details style={{ marginTop: 14 }}>
        <summary>كل الأرقام ومصدرها</summary>
        <div style={{ overflowX: 'auto' }}>
          <table className="ftc-table" style={{ width: '100%' }}>
            <thead>
              <tr>
                <th scope="col">المؤشر</th>
                <th scope="col">القيمة</th>
                <th scope="col">المصدر</th>
              </tr>
            </thead>
            <tbody>
              {report.facts.map((f) => (
                <tr key={f.id}>
                  <th scope="row">{f.labelAr}</th>
                  <td>
                    {f.display}
                    {f.changeDisplay ? ` ${f.changeDisplay}` : ''}
                  </td>
                  <td>
                    <bdi dir="ltr">{f.source}</bdi>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </Card>
  );
}

export function ReportsPanel() {
  const toast = useToast();
  const qc = useQueryClient();
  const [period, setPeriod] = useState<ReportPeriod>('week');
  const [openId, setOpenId] = useState<string | null>(null);
  const list = useQuery({ queryKey: ['agent-reports'], queryFn: listReports });
  const open = useQuery({ queryKey: ['agent-report', openId], queryFn: () => getReport(openId!), enabled: openId !== null });
  const create = useMutation({
    mutationFn: createReport,
    onSuccess: (r) => {
      qc.setQueryData(['agent-report', r.reportId], r);
      setOpenId(r.reportId);
      qc.invalidateQueries({ queryKey: ['agent-reports'] });
    },
    onError: (e) => toast.error(agentErrorMessage(e)),
  });
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <Card>
        <CardHead title="تقرير للإدارة" subtitle="ملخص مكتوب للفترة اللي تختارها، بأرقام من قاعدة البيانات" icon="sparkles" />
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <SelectField id="report-period" label="الفترة" value={period} onChange={(v) => setPeriod(v as ReportPeriod)} options={PERIODS} />
          <Button icon="sparkles" loading={create.isPending} onClick={() => create.mutate(period)}>
            اعمل التقرير
          </Button>
        </div>
      </Card>
      {(create.isPending || open.isLoading) && <Skeleton variant="block" height={240} />}
      {open.isError && <ErrorState onRetry={() => open.refetch()} />}
      {open.data && !create.isPending && <ReportView report={open.data} />}
      <Card>
        <CardHead title="تقارير سابقة" />
        {list.isError && <ErrorState onRetry={() => list.refetch()} />}
        {list.data?.length === 0 && <EmptyState title="لسه مفيش تقارير" message="اختار الفترة واعمل أول تقرير." />}
        <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 6 }}>
          {(list.data ?? []).map((r) => (
            <li key={r.reportId}>
              <Button size="sm" variant="ghost" aria-pressed={openId === r.reportId} onClick={() => setOpenId(r.reportId)}>
                {r.periodLabelAr} · {formatWhen(r.generatedAt)} · {r.source === 'model' ? 'صياغة نموذج' : 'قالب ثابت'}
              </Button>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
