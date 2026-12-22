import { describe, expect, it } from 'vitest';
import { byFirstSetting, circuitGraphsOf } from './circuit-graphs';

const transcript = (circuitGraphs: unknown) =>
  ({ extensions: { inspect: { metadata: { circuitGraphs } } } }) as unknown as Parameters<typeof circuitGraphsOf>[0];
const e = { mlp: [0.1, 0.2], attn: [0, 0.05] };

describe('circuitGraphsOf', () => {
  it('reads the graphs of a sample', () => {
    const g = circuitGraphsOf(
      transcript({
        layers: 2,
        settings: { mlp: 'MLP errors only', lorsa: 'Lorsa replaces attention' },
        variants: { plt: { mlp: { replacement: 0.7, completeness: 0.9, errorByLayer: e } } },
      }),
    );
    expect(g?.variants.plt?.mlp?.replacement).toBe(0.7);
    expect(g?.variants.plt?.mlp?.errorByLayer).toEqual(e);
  });

  it('reads the link to a graph, and leaves out a graph whose link is not https', () => {
    const url = 'https://www.neuronpedia.org/gemma-2-2b/graph?slug=rmf-plt-task-0000';
    const g = circuitGraphsOf(
      transcript({
        layers: 2,
        settings: { mlp: 'MLP errors only' },
        variants: {
          plt: { mlp: { replacement: 0.7, completeness: 0.9, graphUrl: url } },
          clt: { mlp: { replacement: 0.7, completeness: 0.9, graphUrl: 'javascript:alert(1)' } },
        },
      }),
    );
    expect(g?.variants.plt?.mlp?.graphUrl).toBe(url);
    expect(g?.variants.clt).toBeUndefined();
  });

  it('orders replacements by the first setting, highest first, with no score there last', () => {
    const s = (replacement: number) => ({ replacement, completeness: 0.9 });
    const graphs = {
      layers: 2,
      settings: { mlp: 'MLP errors only', attn: 'Attention as error' },
      variants: {
        a: { mlp: s(0.5) },
        b: { attn: s(0.9) },
        c: { mlp: s(0.7) },
        d: { mlp: s(0.5) },
        e: { attn: s(0.1) },
      },
    };
    expect(byFirstSetting(graphs, ['a', 'b', 'c', 'd', 'e'])).toEqual(['c', 'a', 'd', 'b', 'e']);
  });

  it('leaves out a graph of a wrong shape, and gives null with none left', () => {
    const bad = { replacement: 0.7, completeness: 0.9, errorByLayer: { mlp: [0.1], attn: [0] } };
    expect(circuitGraphsOf(transcript({ layers: 2, settings: {}, variants: { plt: { mlp: bad } } }))).toBeNull();
    expect(circuitGraphsOf(transcript(undefined))).toBeNull();
  });
});
