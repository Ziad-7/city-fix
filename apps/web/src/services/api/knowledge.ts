import { http } from './http';

/** Answer from the municipal knowledge collection (POST /me/assistant/ask). It always names its sources. */
export interface KnowledgePassage {
  id: string;
  titleAr: string;
  textAr: string;
  source?: string;
  url?: string;
  checkedOn?: string;
}

export interface KnowledgeAnswer {
  question: string;
  answered: boolean;
  sentences: { textAr: string; citations: string[] }[];
  textAr: string;
  /** model: checked AI wording · passage: the source text itself · none: no source found, so no answer. */
  source: 'model' | 'passage' | 'none';
  noteAr: string;
  emergencyAr: string | null;
  passages: KnowledgePassage[];
}

export const askKnowledge = (question: string) =>
  http<KnowledgeAnswer>('POST', '/me/assistant/ask', { question }, { timeoutMs: 15_000 });

/** A personal message a district employee reviewed and sent about a report the resident made or follows. */
export interface StaffMessage {
  id: string;
  title: string;
  body: string;
  data: { type?: string; incidentId?: string; reportId?: string };
  createdAt: string;
}

export const listStaffMessages = async () =>
  (await http<{ items: StaffMessage[] }>('GET', '/notifications?limit=50')).items.filter((n) => n.data?.type === 'staff_update');
