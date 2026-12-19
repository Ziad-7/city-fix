'use client';

import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Button, Card, CardHead, Notice, TextArea, TextField, useToast } from '@/components/ui';
import type { CitizenUpdateDraft } from '@/domain/agent-types';
import { formatNumber } from '@/lib/format';
import { ApiError } from '@/lib/http';
import { draftCitizenUpdate, newIdempotencyKey, sendCitizenUpdate } from '@/services/agent';

const message = (e: unknown) => (e instanceof ApiError ? e.message : 'حصلت مشكلة، جرّب تاني');

/** Drafts a personal message for the people who reported or follow an incident. Only a person can send it. */
export function CitizenUpdateCard({ incidentId, canAct }: { incidentId: string; canAct: boolean }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [note, setNote] = useState('');
  const [text, setText] = useState('');
  const [draft, setDraft] = useState<CitizenUpdateDraft | null>(null);
  const keyRef = useRef(newIdempotencyKey());

  const write = useMutation({
    mutationFn: () => draftCitizenUpdate(incidentId, note.trim() || undefined),
    onSuccess: (d) => {
      keyRef.current = newIdempotencyKey();
      setDraft(d);
      setText(d.textAr);
    },
    onError: (e) => toast.error(message(e)),
  });
  const send = useMutation({
    mutationFn: () => sendCitizenUpdate(incidentId, { textAr: text.trim(), stateToken: draft!.stateToken }, keyRef.current),
    onSuccess: (r) => {
      toast.success(`الرسالة اتبعتت لـ ${formatNumber(r.sentTo)} من السكان.`);
      setDraft(null);
      setText('');
      setNote('');
      qc.invalidateQueries({ queryKey: ['incident', incidentId] });
    },
    onError: (e) => toast.error(message(e)),
  });

  const total = draft?.recipients.total ?? 0;
  return (
    <Card labelledBy="h-update-title">
      <CardHead id="h-update-title" title="رسالة للسكان" subtitle="مسودة بحالة البلاغ الحالية. مفيش حاجة بتتبعت غير لما تدوس إرسال." icon="send" />
      {!canAct && <Notice tone="gold">ده بلاغ جهة تانية. تقدر تشوفه بس.</Notice>}
      {canAct && (
        <>
          <TextField id="upd-note" label="ملاحظة للمسودة (اختياري)" value={note} onChange={(v) => setNote(v.slice(0, 300))} />
          <div style={{ marginTop: 8 }}>
            <Button size="sm" variant="secondary" icon="sparkles" loading={write.isPending} onClick={() => write.mutate()}>
              {draft ? 'اكتب مسودة تانية' : 'اكتب مسودة'}
            </Button>
          </div>
        </>
      )}
      {draft && canAct && (
        <div style={{ marginTop: 12, display: 'grid', gap: 10 }}>
          <div data-testid="update-source">
            <Notice tone={draft.source === 'model' ? 'ai' : 'gold'} icon="sparkles">
              {draft.source === 'model' ? 'المسودة من النموذج. راجعها قبل الإرسال.' : 'المسودة من قالب ثابت. راجعها قبل الإرسال.'}
            </Notice>
          </div>
          <TextArea id="upd-text" label="نص الرسالة" value={text} onChange={setText} rows={5} maxLength={600} />
          <p style={{ margin: 0, fontSize: 13, color: 'var(--ftc-ink-muted)' }}>
            {'{الاسم}'} و{'{رقم البلاغ}'} بيتملوا لكل ساكن لوحده، ومحدش بيشوف بيانات غيره.
          </p>
          {draft.warnings.map((w) => (
            <Notice key={w} tone="gold">
              {w}
            </Notice>
          ))}
          {total === 0 ? (
            <Notice tone="gold">مفيش مبلغين أو متابعين للبلاغ ده، فمفيش حد تتبعتله.</Notice>
          ) : (
            <Button loading={send.isPending} disabled={text.trim().length < 10 || write.isPending} onClick={() => send.mutate()}>
              ابعت لـ {formatNumber(total)} ({formatNumber(draft.recipients.reporters)} مبلّغ، {formatNumber(draft.recipients.followers)} متابع)
            </Button>
          )}
        </div>
      )}
    </Card>
  );
}
