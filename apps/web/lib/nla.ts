import { jlensChat, type JlensSource, type NeuronpediaModel } from '@/lib/jlens';
import { CANARY, NO_TRAINING } from '@/lib/legal';
import type { Message } from '@openaudit/spec';

// "Open in NLA": a transcript goes to Neuronpedia's `/api/nla/share`. There, a Natural Language
// Autoencoder says in words what the model's activations hold at some tokens.

/** An NLA on Neuronpedia. `hfRepoId`: the model that it reads. */
export interface NlaSource {
  modelId: string;
  id: string;
  label: string;
  hfRepoId: string;
}

/** The NLA for a transcript from a model that has none. */
export const DEFAULT_NLA: NlaSource = {
  modelId: 'gemma-3-27b-it',
  id: 'kitft-l41',
  label: 'Gemma-3-27B-IT',
  hfRepoId: 'google/gemma-3-27b-it',
};

/** Neuronpedia's `/api/nla/sources`. */
export interface NlaSourcesReply {
  sources?: { modelId: string; id: string; model?: { displayName?: string } }[];
}

/** The NLAs, with the repo id of each one's model from `/api/global`. */
export function nlaSources(reply: NlaSourcesReply, models: NeuronpediaModel[]): NlaSource[] {
  return (reply.sources ?? []).map((s) => ({
    modelId: s.modelId,
    id: s.id,
    label: s.model?.displayName || s.modelId,
    hfRepoId: models.find((m) => m.id === s.modelId)?.hfRepoId ?? '',
  }));
}

/** The NLA for a transcript: one of the model that wrote it (`same`), else the default. `names`: our
 * model's name and aliases. A name matches a Hugging Face repo id without case. */
export function nlaFor(names: string[], sources: NlaSource[]): { source: NlaSource; same: boolean } {
  const wanted = names.map((n) => n.toLowerCase());
  const same = sources.find((s) => s.hfRepoId && wanted.includes(s.hfRepoId.toLowerCase()));
  if (same) return { source: same, same: true };
  const isDefault = (s: NlaSource) => s.modelId === DEFAULT_NLA.modelId && s.id === DEFAULT_NLA.id;
  return { source: sources.find(isDefault) ?? sources[0] ?? DEFAULT_NLA, same: false };
}

export interface NlaMessage {
  role: 'user' | 'assistant';
  content: string;
}

/** A transcript for the NLA: its messages, or why Neuronpedia would refuse it. `notes`: how the
 * messages differ from the transcript. */
export interface NlaOption {
  messages: NlaMessage[];
  refusal: string | null;
  notes: string[];
}

// Neuronpedia's limits (`/api/nla/share`).
const MAX_CHARS = 16384;
const MAX_COMMENT_CHARS = 512;

/**
 * A thread as NLA chat. Neuronpedia's NLAs read only user and assistant messages in turn, with no
 * thinking. So the system prompt goes at the start of the first user message, and messages in a row
 * from one role become one.
 */
export function nlaProps(thread: Message[]): NlaOption {
  const refuse = (refusal: string): NlaOption => ({ messages: [], refusal, notes: [] });
  const chat = jlensChat(thread, { thinking: false });
  if (chat.hasToolCalls) return refuse('The NLA does not read tool calls.');
  const messages: NlaMessage[] = [];
  let system = false;
  for (const m of chat.messages) {
    if (!m.content.trim()) continue;
    system ||= m.role === 'system';
    const role = m.role === 'assistant' ? 'assistant' : 'user';
    const last = messages.at(-1);
    if (last?.role === role) last.content += `\n\n${m.content}`;
    else messages.push({ role, content: m.content });
  }
  if (!messages.length) return refuse('The transcript has no messages.');
  if (messages[0].role !== 'user') return refuse('The NLA needs a transcript that starts with a user message.');
  const chars = messages.reduce((n, m) => n + m.content.length, 0);
  const num = (n: number) => n.toLocaleString('en-US');
  if (chars > MAX_CHARS)
    return refuse(`The transcript is longer than the ${num(MAX_CHARS)}-character limit (it has ${num(chars)}).`);
  return {
    messages,
    refusal: null,
    notes: [
      ...(chat.hasThinking ? ['Sends the transcript without thinking.'] : []),
      ...(system ? ['The system prompt goes in the first user message.'] : []),
    ],
  };
}

/** The share's comment, as Markdown: the sample and its link, the model that wrote the transcript
 * when it is not the NLA's (`same`), then the request not to train on it, with the canary. It cuts
 * the first lines, not the last, to fit Neuronpedia's limit. */
export function nlaComment(a: JlensSource & { nla: NlaSource; same: boolean }): string {
  const lines = [`OpenAudit: ${a.evalName} ${a.sample} on ${a.modelName}. ${a.url}`];
  if (!a.same) lines.push(`**Warning:** ${a.modelName} wrote this transcript, but this NLA reads ${a.nla.label}.`);
  const tail = `  \n${NO_TRAINING}  \n${CANARY}`;
  return lines.join('  \n').slice(0, MAX_COMMENT_CHARS - tail.length) + tail;
}

/** The share request. Neuronpedia picks the tokens to explain; the reader can add more there. */
export const nlaShareBody = ({ modelId, id }: NlaSource, messages: NlaMessage[], comment: string) => ({
  modelId,
  nlaSourceId: id,
  messages,
  comment,
});
