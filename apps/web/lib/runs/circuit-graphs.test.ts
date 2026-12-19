import { describe, expect, it } from 'vitest';
import { circuitGraphsOf } from './circuit-graphs';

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

  it('leaves out a graph of a wrong shape, and gives null with none left', () => {
    const bad = { replacement: 0.7, completeness: 0.9, errorByLayer: { mlp: [0.1], attn: [0] } };
    expect(circuitGraphsOf(transcript({ layers: 2, settings: {}, variants: { plt: { mlp: bad } } }))).toBeNull();
    expect(circuitGraphsOf(transcript(undefined))).toBeNull();
  });
});
