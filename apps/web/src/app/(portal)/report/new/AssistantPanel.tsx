'use client';

import { useState } from 'react';
import { useTr } from '@/i18n';
import { sendAssistantTurn, type AssistantDraft, type AssistantTurn } from '@/services/api/assistant';

type Line = { who: 'me' | 'fixfirst'; text: string };

/**
 * FixFirst conversation: the resident writes in everyday Arabic, the assistant asks one question or
 * returns an editable formal draft. "Use this draft" only fills the form below; the report is sent by
 * the form's normal "Send report" button (existing POST /reports with its Idempotency-Key).
 */
export function AssistantPanel({
  pin,
  address,
  onUseDraft,
}: {
  pin: { lat: number; lng: number } | null;
  address: string;
  onUseDraft: (draft: AssistantDraft) => void;
}) {
  const tr = useTr();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [turn, setTurn] = useState<AssistantTurn | null>(null);

  const send = async () => {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    setError(null);
    setLines((l) => [...l, { who: 'me', text: value }]);
    setText('');
    try {
      const next = await sendAssistantTurn({
        text: value,
        ...(turn ? { conversationId: turn.conversationId, draftVersion: turn.draftVersion } : {}),
        ...(pin ? { pin } : {}),
        ...(address.trim() ? { address: address.trim() } : {}),
      });
      setTurn(next);
      setLines((l) => [...l, { who: 'fixfirst', text: next.kind === 'question' ? (next.questionAr ?? '') : (next.draft?.textAr ?? '') }]);
    } catch (e) {
      // Entered text stays on screen; the normal form below still works without the assistant.
      setError(e instanceof Error && e.message ? e.message : tr('المساعد مش متاح دلوقتي. كمّل البلاغ من الفورم تحت.', 'The assistant is unavailable. Continue with the form below.'));
      setText(value);
      setLines((l) => l.slice(0, -1));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <section className="ftc-card r-sec" aria-label={tr('اكتب المشكلة بالعامية', 'Describe it in your words')}>
        <button className="ftc-btn ftc-btn--secondary" type="button" onClick={() => setOpen(true)} data-testid="assistant-open">
          {tr('اكتب المشكلة بالعامية وأنا أجهّز البلاغ', 'Describe it in your words and I’ll draft the report')}
        </button>
      </section>
    );
  }

  return (
    <section className="ftc-card r-sec" aria-labelledby="h-asst" data-testid="assistant-panel">
      <h2 className="w-h3" id="h-asst">{tr('مساعد البلاغ (FixFirst)', 'Report assistant (FixFirst)')}</h2>
      <p className="ftc-help">
        {tr('المساعد بيكتب مسودة بس. مفيش حاجة بتتبعت غير لما تدوس «ابعت البلاغ». المحادثة بتتمسح تلقائي بعد يوم.', 'The assistant only drafts. Nothing is sent until you press “Send report”. The conversation is deleted automatically after a day.')}
      </p>
      <ol aria-live="polite" style={{ listStyle: 'none', padding: 0, margin: '8px 0', display: 'grid', gap: 6 }}>
        {lines.map((l, i) => (
          <li key={i} style={{ justifySelf: l.who === 'me' ? 'start' : 'end', maxWidth: '90%', padding: '6px 10px', borderRadius: 10, background: l.who === 'me' ? 'var(--ftc-surface-2, #f1f1f1)' : 'var(--ftc-ai-bg, #eef4ff)' }}>
            {l.text}
          </li>
        ))}
      </ol>
      {turn ? (
        <p className="ftc-help" data-testid="assistant-source" data-source={turn.source}>
          {turn.source === 'model'
            ? tr('التحليل: نموذج ذكاء اصطناعي.', 'Analysis: AI model.')
            : turn.source === 'mixed'
              ? tr('التحليل: نموذج ذكاء اصطناعي مع قواعد ثابتة.', 'Analysis: AI model with fixed rules.')
              : tr('التحليل: قواعد ثابتة من غير نموذج ذكاء اصطناعي.', 'Analysis: fixed rules, no AI model.')}{' '}
          {turn.wordingSource === 'model'
            ? tr('الصياغة: النموذج، ومتراجعة آلياً.', 'Wording: AI model, checked automatically.')
            : tr('الصياغة: قالب ثابت.', 'Wording: fixed template.')}
        </p>
      ) : null}
      {turn?.emergency ? (
        <div className="a-err" role="alert">
          {turn.emergency.messageAr}
        </div>
      ) : null}
      {turn && turn.duplicateCandidates.length > 0 ? (
        <p className="ftc-help">
          {tr('في بلاغات قريبة شبه دي، تقدر تتابعها من الفورم تحت بدل بلاغ جديد:', 'Similar nearby reports exist; you can follow one from the form below:')}{' '}
          {turn.duplicateCandidates.map((d) => d.title).join('، ')}
        </p>
      ) : null}
      <div className="ftc-field">
        <label className="w-sr" htmlFor="asst-text">
          {tr('رسالتك', 'Your message')}
        </label>
        <textarea
          className="ftc-textarea"
          id="asst-text"
          rows={2}
          maxLength={1000}
          value={text}
          placeholder={tr('مثلاً: في ماسورة مكسورة والمياه مغرقة الشارع من امبارح', 'e.g. A broken pipe has been flooding the street since yesterday')}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          data-testid="assistant-input"
        />
      </div>
      {error ? <span className="a-err" role="alert">{error}</span> : null}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
        <button className="ftc-btn ftc-btn--primary" type="button" disabled={busy || !text.trim()} onClick={() => void send()} data-testid="assistant-send">
          {busy ? <span className="a-spin a-spin--on-red" aria-hidden="true" /> : null}
          {tr('ابعت للمساعد', 'Send to assistant')}
        </button>
        {turn?.kind === 'draft' && turn.draft ? (
          <button className="ftc-btn ftc-btn--secondary" type="button" onClick={() => onUseDraft(turn.draft as AssistantDraft)} data-testid="assistant-use-draft">
            {tr('استخدم المسودة في البلاغ (تقدر تعدّلها)', 'Use this draft in the report (you can edit it)')}
          </button>
        ) : null}
      </div>
      {turn?.kind === 'draft' ? (
        <p className="ftc-help">{tr('الشدة والسبب مش مؤكدين؛ الفريق المختص هو اللي بيحددهم.', 'Severity and cause are not confirmed; the responsible team decides them.')}</p>
      ) : null}
    </section>
  );
}
