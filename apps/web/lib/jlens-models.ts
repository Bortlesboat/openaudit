'use client';

import { NEXT_PUBLIC_NEURONPEDIA_URL } from '@/lib/env';
import { jlensModelsFromGlobal, type JlensModel, type NeuronpediaModel } from '@/lib/jlens';
import { nlaSources, type NlaSource } from '@/lib/nla';
import { useEffect, useState } from 'react';

const reply = async (path: string, init?: RequestInit) => {
  const r = await fetch(`${NEXT_PUBLIC_NEURONPEDIA_URL}${path}`, init);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
};

// One fetch for each page load. Only these fields stay in memory; the full reply is large.
let global: Promise<{ jlens: JlensModel[]; models: NeuronpediaModel[] } | null> | null = null;
let nlas: Promise<NlaSource[] | null> | null = null;

function loadGlobal() {
  global ??= reply('/api/global', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
    .then((g: { models?: NeuronpediaModel[] }) => ({
      jlens: jlensModelsFromGlobal(g),
      models: (g.models ?? []).map(({ id, hfRepoId }) => ({ id, hfRepoId })),
    }))
    .catch(() => null);
  return global;
}

/** Neuronpedia's J-Lens models, or null if `/api/global` fails. */
export async function loadJlensModels(): Promise<JlensModel[] | null> {
  return (await loadGlobal())?.jlens ?? null;
}

/** Neuronpedia's NLAs, or null if a request fails. */
export function loadNlaSources(): Promise<NlaSource[] | null> {
  nlas ??= Promise.all([reply('/api/nla/sources'), loadGlobal()])
    .then(([r, g]) => g && nlaSources(r, g.models))
    .catch(() => null);
  return nlas;
}

/** Clears the cache. For tests. */
export function resetJlensModels() {
  global = null;
  nlas = null;
}

function useLoaded<T>(get: () => Promise<T>, load = true): T | undefined {
  const [state, setState] = useState<T | undefined>(undefined);
  useEffect(() => {
    if (!load) return;
    let live = true;
    void get().then((v) => live && setState(v));
    return () => {
      live = false;
    };
  }, [get, load]);
  return state;
}

/** Neuronpedia's J-Lens models: undefined while they load, null if they do not. With `load` false,
 * they do not load yet (undefined). */
export const useJlensModels = (load = true) => useLoaded(loadJlensModels, load);

/** Neuronpedia's NLAs: undefined while they load, null if they do not. */
export const useNlaSources = () => useLoaded(loadNlaSources);
