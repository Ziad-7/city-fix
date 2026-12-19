'use client';

import { useState } from 'react';
import dynamic from 'next/dynamic';
import { Button, Card, CardHead, Notice, Skeleton } from '@/components/ui';
import type { Plan, PolicyId } from '@/domain/agent-types';
import { formatDecimal, formatNumber } from '@/lib/format';

const RouteMap = dynamic(() => import('./RouteMap').then((m) => ({ default: m.RouteMap })), {
  ssr: false,
  loading: () => <Skeleton variant="block" height={420} />,
});

// Kept beside the map (not imported from it) so Leaflet stays out of the server bundle.
const SWATCH = ['#257de0', '#f47230', '#00b894'];

export function RouteMapCard({ plan }: { plan: Plan }) {
  const valid = plan.alternatives.filter((a) => a.status === 'valid' && (a.routes ?? []).length > 0);
  const [policy, setPolicy] = useState<PolicyId>(plan.recommendedPolicy);
  const [vehicle, setVehicle] = useState<number | null>(null);
  const [stop, setStop] = useState<string | null>(null);
  const alt = valid.find((a) => a.policy === policy) ?? valid[0];
  if (!alt) return null;
  const routes = alt.routes ?? [];
  const shown = vehicle === null ? routes : routes.filter((r) => r.vehicleIndex === vehicle);

  return (
    <Card>
      <CardHead title="خريطة المسارات" subtitle="دوس على عربية أو محطة عشان تتابع خط سيرها" icon="map" />
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
        <div role="group" aria-label="السياسة المعروضة" style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {valid.map((a) => (
            <Button
              key={a.policy}
              size="sm"
              variant={a.policy === alt.policy ? 'primary' : 'secondary'}
              aria-pressed={a.policy === alt.policy}
              onClick={() => {
                setPolicy(a.policy);
                setVehicle(null);
                setStop(null);
              }}
            >
              {a.labelAr}
            </Button>
          ))}
        </div>
        <div role="group" aria-label="العربيات" style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {routes.map((r) => (
            <Button
              key={r.vehicleIndex}
              size="sm"
              variant={vehicle === r.vehicleIndex ? 'primary' : 'ghost'}
              aria-pressed={vehicle === r.vehicleIndex}
              onClick={() => setVehicle(vehicle === r.vehicleIndex ? null : r.vehicleIndex)}
            >
              <span
                aria-hidden
                style={{ display: 'inline-block', width: 14, height: 14, borderRadius: 4, background: SWATCH[r.vehicleIndex] ?? '#5A5A5A', border: '2px solid #fff' }}
              />
              عربية {formatNumber(r.vehicleIndex + 1)}
            </Button>
          ))}
        </div>
      </div>
      <div data-testid="route-map" style={{ height: 420, borderRadius: 14, overflow: 'hidden', position: 'relative', zIndex: 0 }}>
        <RouteMap alt={alt} depot={plan.constraints.depot} activeVehicle={vehicle} activeStop={stop} onSelectStop={setStop} />
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, marginTop: 12 }}>
        {shown.map((r) => (
          <div key={r.vehicleIndex}>
            <strong>
              عربية {formatNumber(r.vehicleIndex + 1)} · {formatDecimal(r.loadKg)} كيلو · {formatDecimal(r.distanceMeters / 1000)} كم
            </strong>
            <ol style={{ margin: '4px 0 0', paddingInlineStart: 22, listStyle: 'decimal' }}>
              {r.stops.map((s) => (
                <li key={s.pickupId}>
                  <button
                    type="button"
                    aria-pressed={stop === s.pickupId}
                    onClick={() => setStop(stop === s.pickupId ? null : s.pickupId)}
                    style={{ background: 'none', border: 0, padding: '4px 0', cursor: 'pointer', color: 'inherit', font: 'inherit', textDecoration: 'underline', fontWeight: stop === s.pickupId ? 700 : 400 }}
                  >
                    <bdi dir="ltr">{s.pickupId}</bdi>
                  </button>
                </li>
              ))}
            </ol>
          </div>
        ))}
      </div>
      <Notice tone="gold" className="mt-3">
        الخطوط مستقيمة بين المحطات ومش طرق فعلية. المربع الأسود هو المخزن، وعلامة × طلب متأجل.
      </Notice>
    </Card>
  );
}
