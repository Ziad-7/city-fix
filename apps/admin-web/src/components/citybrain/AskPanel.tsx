'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Button, Card, CardHead, Notice, TextField, useToast } from '@/components/ui';
import type { KnowledgeAnswer } from '@/domain/agent-types';
import { agentErrorMessage, askKnowledge } from '@/services/agent';

const EXAMPLES = ['إمتى البلاغ يعتبر متأخر؟', 'اعتماد خطة الجمع بيحرّك العربيات؟', 'حرق المخلفات في الشارع ممنوع بأي قانون؟'];

const SOURCE: Record<KnowledgeAnswer['source'], string> = {
  model: 'الإجابة من النموذج، ومتراجعة على المصادر اللي تحت.',
  passage: 'ده نص المصدر نفسه، لأن صياغة النموذج مكانتش متاحة أو معدتش المراجعة.',
  none: 'ملقيناش مصدر يجاوب على السؤال، فمش هنخمّن.',
};

export function AskPanel() {
  const toast = useToast();
  const [question, setQuestion] = useState('');
  const ask = useMutation({ mutationFn: askKnowledge, onError: (e) => toast.error(agentErrorMessage(e)) });
  const submit = (text: string) => {
    const clean = text.trim();
    if (clean.length < 3) return;
    setQuestion(clean);
    ask.mutate(clean);
  };
  const a = ask.data;
  const order = a ? a.passages.map((p) => p.id) : [];
  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <Card>
        <CardHead title="اسأل دليل الحي" subtitle="إجابات من مصادر محددة: قواعد التطبيق، القوانين المنشورة، وإرشادات الفرز" icon="search" />
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit(question);
          }}
          style={{ display: 'grid', gap: 10 }}
        >
          <TextField id="kb-question" label="السؤال" value={question} onChange={(v) => setQuestion(v.slice(0, 300))} />
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Button type="submit" loading={ask.isPending} disabled={question.trim().length < 3}>
              اسأل
            </Button>
            {EXAMPLES.map((e) => (
              <Button key={e} size="sm" variant="ghost" disabled={ask.isPending} onClick={() => submit(e)}>
                {e}
              </Button>
            ))}
          </div>
        </form>
      </Card>
      {a && !ask.isPending && (
        <Card>
          <CardHead title={a.question} />
          <div data-testid="kb-source">
            <Notice tone={a.source === 'model' ? 'ai' : 'gold'} icon="sparkles">
              {SOURCE[a.source]}
            </Notice>
          </div>
          {a.emergencyAr && (
            <Notice tone="danger" className="mt-3">
              {a.emergencyAr}
            </Notice>
          )}
          <p style={{ lineHeight: 1.9, margin: '12px 0' }}>
            {a.answered
              ? a.sentences.map((s, i) => (
                  <span key={i}>
                    {s.textAr}{' '}
                    {s.citations.map((c) => (
                      <a key={c} href={`#kb-${c}`} aria-label={`المصدر ${order.indexOf(c) + 1}`}>
                        [{order.indexOf(c) + 1}]
                      </a>
                    ))}{' '}
                  </span>
                ))
              : a.textAr}
          </p>
          {a.passages.length > 0 && (
            <ol style={{ margin: 0, paddingInlineStart: 22, listStyle: 'decimal', display: 'grid', gap: 10 }}>
              {a.passages.map((p) => (
                <li key={p.id} id={`kb-${p.id}`}>
                  <strong>{p.titleAr}</strong>
                  <div style={{ fontSize: 14 }}>{p.textAr}</div>
                  <div style={{ fontSize: 13, color: 'var(--ftc-ink-muted)' }}>
                    {p.url ? (
                      <a href={p.url} target="_blank" rel="noopener noreferrer">
                        {p.source}
                      </a>
                    ) : (
                      p.source
                    )}
                    {p.checkedOn ? ` · اتراجع ${p.checkedOn}` : ''}
                  </div>
                </li>
              ))}
            </ol>
          )}
          <p style={{ fontSize: 13, color: 'var(--ftc-ink-muted)', marginBottom: 0 }}>{a.noteAr}</p>
        </Card>
      )}
    </div>
  );
}
