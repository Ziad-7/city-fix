'use client';

import { useEffect, useMemo } from 'react';
import L from 'leaflet';
import { AttributionControl, MapContainer, Marker, Polyline, TileLayer, Tooltip, useMap } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import type { Alternative, Depot } from '@/domain/agent-types';
import { formatDecimal, formatNumber } from '@/lib/format';

// The first three hues are safe to tell apart for colour-blind readers. Later vehicles share the neutral ink
// with a dash pattern, and every stop also carries its vehicle number, so colour is never the only clue.
const VEHICLE_COLORS = ['#257de0', '#f47230', '#00b894'];
const NEUTRAL = '#5A5A5A';

export const vehicleColor = (index: number) => VEHICLE_COLORS[index] ?? NEUTRAL;

const stopIcon = (order: number, color: string, dimmed: boolean) =>
  L.divIcon({
    className: 'ftc-divicon',
    html: `<div style="width:28px;height:28px;border-radius:50%;background:#fff;border:4px solid ${color};color:#161616;display:grid;place-items:center;font:700 12px system-ui;box-shadow:0 0 0 2px #fff;opacity:${dimmed ? 0.35 : 1}">${order}</div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
  });

const depotIcon = L.divIcon({
  className: 'ftc-divicon',
  html: '<div style="width:30px;height:30px;border-radius:8px;background:#161616;color:#fff;display:grid;place-items:center;font:700 15px system-ui;box-shadow:0 0 0 2px #fff">⌂</div>',
  iconSize: [30, 30],
  iconAnchor: [15, 15],
});

const deferredIcon = L.divIcon({
  className: 'ftc-divicon',
  html: '<div style="width:22px;height:22px;border-radius:6px;background:#fff;border:2px dashed #5A5A5A;color:#5A5A5A;display:grid;place-items:center;font:700 12px system-ui">×</div>',
  iconSize: [22, 22],
  iconAnchor: [11, 11],
});

function FitBounds({ points }: { points: [number, number][] }) {
  const map = useMap();
  useEffect(() => {
    if (points.length > 0) map.fitBounds(L.latLngBounds(points), { padding: [36, 36], maxZoom: 16 });
  }, [map, points]);
  return null;
}

export interface RouteMapProps {
  alt: Alternative;
  depot: Depot;
  /** Vehicle to emphasise, or null to show every route equally. */
  activeVehicle: number | null;
  activeStop: string | null;
  onSelectStop: (pickupId: string | null) => void;
}

export function RouteMap({ alt, depot, activeVehicle, activeStop, onSelectStop }: RouteMapProps) {
  const routes = useMemo(() => alt.routes ?? [], [alt.routes]);
  const deferred = useMemo(
    () => (alt.deferred ?? []).filter((d): d is typeof d & { lat: number; lng: number } => d.lat !== undefined && d.lng !== undefined),
    [alt.deferred],
  );
  const start: [number, number] = [depot.lat, depot.lng];
  const points = useMemo<[number, number][]>(
    () => [[depot.lat, depot.lng], ...routes.flatMap((r) => r.stops.map((s): [number, number] => [s.lat, s.lng])), ...deferred.map((d): [number, number] => [d.lat, d.lng])],
    [routes, deferred, depot.lat, depot.lng],
  );

  return (
    <div dir="ltr" style={{ height: '100%' }}>
      <MapContainer center={start} zoom={14} zoomControl attributionControl={false} scrollWheelZoom={false} style={{ height: '100%', width: '100%' }}>
        <TileLayer
          url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
          maxZoom={19}
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
        />
        <AttributionControl position="bottomleft" prefix={false} />
        <FitBounds points={points} />
        {routes.map((r) => {
          const dimmed = activeVehicle !== null && activeVehicle !== r.vehicleIndex;
          const path: [number, number][] = [start, ...r.stops.map((s): [number, number] => [s.lat, s.lng]), start];
          return (
            <Polyline
              key={`${alt.policy}-${r.vehicleIndex}`}
              positions={path}
              pathOptions={{
                color: vehicleColor(r.vehicleIndex),
                weight: dimmed ? 2 : 4,
                opacity: dimmed ? 0.3 : 0.9,
                dashArray: r.vehicleIndex >= VEHICLE_COLORS.length ? '8 6' : undefined,
              }}
            >
              <Tooltip sticky className="ftc-tip">
                عربية {formatNumber(r.vehicleIndex + 1)} · {formatDecimal(r.loadKg)} كيلو · {formatDecimal(r.distanceMeters / 1000)} كم
              </Tooltip>
            </Polyline>
          );
        })}
        {routes.flatMap((r) =>
          r.stops.map((s, i) => (
            <Marker
              key={`${alt.policy}-${s.pickupId}`}
              position={[s.lat, s.lng]}
              icon={stopIcon(i + 1, vehicleColor(r.vehicleIndex), activeVehicle !== null && activeVehicle !== r.vehicleIndex)}
              title={`عربية ${r.vehicleIndex + 1} · محطة ${i + 1} · ${s.pickupId}`}
              zIndexOffset={activeStop === s.pickupId ? 2000 : 0}
              eventHandlers={{ click: () => onSelectStop(activeStop === s.pickupId ? null : s.pickupId) }}
            >
              <Tooltip key={activeStop === s.pickupId ? 'open' : 'hover'} direction="top" offset={[0, -16]} permanent={activeStop === s.pickupId} className="ftc-tip">
                عربية {formatNumber(r.vehicleIndex + 1)} · محطة {formatNumber(i + 1)} · {s.pickupId}
              </Tooltip>
            </Marker>
          )),
        )}
        {deferred.map((d) => (
          <Marker
            key={`${alt.policy}-deferred-${d.pickupId}`}
            position={[d.lat, d.lng]}
            icon={deferredIcon}
            title={`متأجل · ${d.pickupId}`}
            eventHandlers={{ click: () => onSelectStop(activeStop === d.pickupId ? null : d.pickupId) }}
          >
            <Tooltip key={activeStop === d.pickupId ? 'open' : 'hover'} direction="top" offset={[0, -12]} permanent={activeStop === d.pickupId} className="ftc-tip">
              متأجل · {d.pickupId} · {formatDecimal(d.estimatedKg)} كيلو
            </Tooltip>
          </Marker>
        ))}
        <Marker position={start} icon={depotIcon} title="المخزن" zIndexOffset={1000}>
          <Tooltip direction="top" offset={[0, -16]} className="ftc-tip">
            المخزن (البداية والنهاية)
          </Tooltip>
        </Marker>
      </MapContainer>
    </div>
  );
}
