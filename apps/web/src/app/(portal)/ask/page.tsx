'use client';

import { useState } from 'react';
import { useTr } from '@/i18n';
import { usePageTitle } from '@/lib/usePageTitle';
import { localDigits } from '@/utils/digits';
import { API_MODE } from '@/services';
import { askKnowledge, type KnowledgeAnswer } from '@/services/api/knowledge';
import { StateMessage } from '@/ui/StateMessage';

const EXAMPLES = ['أرمي زيت القلي فين؟', 'ينفع أبلغ من غير ما اسمي يظهر؟', 'بلاعة مفتوحة بتتصلح في قد إيه؟'];

/** اسأل دليل الحي: questions answered only from named sources. No source means no answer. */
export default function AskPage() {
  const tr = useTr();
  usePageTitle(tr('اسأل دليل الحي', 'Ask the city guide'));
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [answer, setAnswer] = useState<KnowledgeAnswer | null>(null);

  const ask = async (question: string) => {
    const clean = question.trim();
    if (clean.length < 3 || busy) return;
    setText(clean);
    setBusy(true);
    setError(null);
    try {
      setAnswer(await askKnowledge(clean));
    } catch (e) {
      setAnswer(null);
      setError(e instanceof Error && e.message ? e.message : tr('مقدرناش نجاوب دلوقتي. جرّب تاني.', "We couldn't answer right now. Try again."));
    } finally {
      setBusy(false);
    }
  };
  const order = answer?.passages.map((p) => p.id) ?? [];

  return (
    <main className="ftc-web-main" id="main">
      <div className="w-page-head">
        <div>
          <h1 className="w-h1">{tr('اسأل دليل الحي', 'Ask the city guide')}</h1>
          <p className="w-sub">{tr('إجابات من مصادر مكتوبة عن الفرز والبلاغات والقوانين. لو مفيش مصدر، هنقولك.', 'Answers from written sources about sorting, reports and rules, in Arabic. If there is no source, we say so.')}</p>
        </div>
      </div>
      {API_MODE !== 'api' ? (
        <StateMessage icon="info" title={tr('الخدمة محتاجة السيرفر', 'This needs the live server')} body={tr('النسخة التجريبية من غير سيرفر مش بتجاوب على الأسئلة.', 'The offline demo cannot answer questions.')} />
      ) : (
        <section className="ftc-card r-sec">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void ask(text);
            }}
          >
            <div className="ftc-field">
              <label htmlFor="ask-text">{tr('سؤالك', 'Your question')}</label>
              <input className="ftc-input" id="ask-text" type="text" maxLength={300} value={text} onChange={(e) => setText(e.target.value)} data-testid="ask-input" />
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
              <button className="ftc-btn ftc-btn--primary" type="submit" disabled={busy || text.trim().length < 3} data-testid="ask-send">
                {busy ? <span className="a-spin a-spin--on-red" aria-hidden="true" /> : null}
                {tr('اسأل', 'Ask')}
              </button>
              {EXAMPLES.map((e) => (
                <button key={e} className="ftc-btn ftc-btn--secondary ftc-btn--sm" type="button" disabled={busy} onClick={() => void ask(e)}>
                  {e}
                </button>
              ))}
            </div>
          </form>
          {error ? <p className="a-err" role="alert">{error}</p> : null}
          <div aria-live="polite">
            {answer && !busy ? (
              <div style={{ marginTop: 16 }} data-testid="ask-answer" data-source={answer.source}>
                {answer.emergencyAr ? <div className="a-err" role="alert">{answer.emergencyAr}</div> : null}
                <p style={{ lineHeight: 1.9 }} dir="rtl">
                  {answer.answered
                    ? answer.sentences.map((s, i) => (
                        <span key={i}>
                          {s.textAr}{' '}
                          {s.citations.map((c) => (
                            <a key={c} href={`#src-${c}`} aria-label={tr(`المصدر ${order.indexOf(c) + 1}`, `Source ${order.indexOf(c) + 1}`)}>
                              [{localDigits(String(order.indexOf(c) + 1))}]
                            </a>
                          ))}{' '}
                        </span>
                      ))
                    : answer.textAr}
                </p>
                <p className="ftc-help">
                  {answer.source === 'model'
                    ? tr('الصياغة من نموذج ذكاء اصطناعي، ومتراجعة على المصادر دي.', 'Worded by an AI model and checked against these sources.')
                    : answer.source === 'passage'
                      ? tr('ده نص المصدر نفسه.', 'This is the source text itself.')
                      : tr('مش هنخمّن إجابة من غير مصدر.', 'We do not guess without a source.')}
                </p>
                {answer.passages.length > 0 ? (
                  <ol style={{ paddingInlineStart: 22, listStyle: 'decimal', display: 'grid', gap: 10 }}>
                    {answer.passages.map((p) => (
                      <li key={p.id} id={`src-${p.id}`}>
                        <b>{p.titleAr}</b>
                        <span className="w-m" style={{ display: 'block' }}>{p.textAr}</span>
                        <span className="w-m" style={{ display: 'block' }}>
                          {p.url ? (
                            <a href={p.url} target="_blank" rel="noopener noreferrer">
                              {p.source}
                            </a>
                          ) : (
                            p.source
                          )}
                        </span>
                      </li>
                    ))}
                  </ol>
                ) : null}
                <p className="ftc-help">{answer.noteAr}</p>
              </div>
            ) : null}
          </div>
        </section>
      )}
    </main>
  );
}
