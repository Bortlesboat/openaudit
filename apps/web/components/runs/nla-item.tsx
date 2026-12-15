'use client';

import { DropdownMenuItem } from '@/components/ui/dropdown-menu';
import type { JlensSource } from '@/lib/jlens';
import { useNlaSources } from '@/lib/jlens-models';
import { DEFAULT_NLA, nlaComment, nlaFor, nlaShareBody, type NlaOption } from '@/lib/nla';
import { ExternalLink } from 'lucide-react';
import { useState } from 'react';
import { NOTE, postInTab } from './neuronpedia-tab';

/**
 * The "Open in NLA" item of the "Interpretability" menu. The NLA is the one on Neuronpedia for the
 * model that wrote the transcript, else the default one, with a note. The menu mounts it when it
 * opens, so a page with many menus asks Neuronpedia for its NLAs only then.
 */
export function NlaItem({ names, source, nla }: { names: string[]; source: JlensSource; nla: NlaOption }) {
  const sources = useNlaSources();
  const [tabBlocked, setTabBlocked] = useState(false);
  const checking = sources === undefined;
  const { source: model, same } = nlaFor(names, sources ?? [DEFAULT_NLA]);
  const refusal = nla.refusal ?? (tabBlocked ? 'The browser blocked the new tab.' : null);
  return (
    <>
      <DropdownMenuItem
        className="cursor-pointer font-medium"
        title={
          same
            ? `See in words what ${model.label} holds at some tokens of the transcript, on Neuronpedia.`
            : `Replay the transcript on ${model.label} and see in words what it holds at some tokens, on Neuronpedia.`
        }
        disabled={checking || !!nla.refusal}
        onSelect={(e) => {
          const share = nlaShareBody(model, nla.messages, nlaComment({ ...source, nla: model, same }));
          const opened = postInTab('NLA', model.label, JSON.stringify(share));
          setTabBlocked(!opened);
          // The menu stays open to show why.
          if (!opened) e.preventDefault();
        }}
      >
        <ExternalLink />
        <span>Open in NLA{!checking && !same && <span className="text-amber-700"> ({model.label})</span>}</span>
      </DropdownMenuItem>
      {refusal && <p className={`${NOTE} text-rose-700`}>{refusal}</p>}
      {!nla.refusal && checking && <p className={`${NOTE} text-slate-500`}>Getting the NLAs from Neuronpedia…</p>}
      {!checking && !same && (
        <p className={`${NOTE} text-amber-700`}>
          Neuronpedia has no NLA for {source.modelName}. It opens on {model.label}.
        </p>
      )}
      {!refusal && !checking && nla.notes.length > 0 && (
        <p className={`${NOTE} text-slate-500`}>{nla.notes.join(' ')}</p>
      )}
    </>
  );
}
