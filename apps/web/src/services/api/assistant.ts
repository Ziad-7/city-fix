import { http } from './http';

/** FixFirst conversation (POST /me/assistant/turns). A turn never files a report. */
export interface AssistantDraft {
  textAr: string;
  categoryId: string;
  severitySuggested: string | null;
  severityConfirmed: false;
}

export interface AssistantTurn {
  conversationId: string;
  draftVersion: number;
  kind: 'question' | 'draft';
  questionAr: string | null;
  draft: AssistantDraft | null;
  previousDraftInvalidated: boolean;
  suggestedCategory: string | null;
  missingFields: string[];
  duplicateCandidates: { incidentId: string; title: string; distanceM: number; status: string }[];
  emergency: { emergency: true; messageAr: string } | null;
  facts: { timing?: string; locationText?: string };
  /** Who analysed the message: the AI model, the rules, or both. */
  source: 'model' | 'mixed' | 'fallback';
  /** Who worded the question or draft shown to the resident. */
  wordingSource?: 'model' | 'template';
  submitted: false;
}

export interface AssistantTurnInput {
  text: string;
  conversationId?: string;
  draftVersion?: number;
  pin?: { lat: number; lng: number };
  address?: string;
}

export const sendAssistantTurn = (input: AssistantTurnInput) =>
  http<AssistantTurn>('POST', '/me/assistant/turns', input, { timeoutMs: 12_000 });

