import { describe, expect, it, vi } from 'vitest';

const db = vi.hoisted(() => ({
  evalSampleIssue: { findMany: vi.fn(), updateMany: vi.fn() },
  evalVersion: { findUnique: vi.fn() },
  siteEvent: { createMany: vi.fn().mockResolvedValue({ count: 1 }) },
  $queryRaw: vi.fn(),
}));
vi.mock('@/lib/db', () => ({ prisma: db }));
vi.mock('@/lib/server/runs', () => ({ samplePath: () => '/samples/x' }));

const { reviewIssues } = await import('./sample-issues');

describe('reviewIssues', () => {
  it('adds one data fix event for the issues that it confirms', async () => {
    db.evalSampleIssue.findMany.mockResolvedValue([{ id: 'b' }, { id: 'a' }]);
    db.evalSampleIssue.updateMany.mockResolvedValue({ count: 2 });
    db.evalVersion.findUnique.mockResolvedValue({ version: '1', eval: { slug: 'ev', displayName: 'Eval' } });
    expect(await reviewIssues('v1', ['a', 'b', 'c'], 'confirmed', 'staff@example.com')).toBe(2);
    expect(db.$queryRaw).toHaveBeenCalled();
    const [{ data }] = db.siteEvent.createMany.mock.calls[0]!;
    expect(data).toEqual([
      expect.objectContaining({
        kind: 'eval_data_fix',
        evalSlug: 'ev',
        evalVersion: '1',
        data: { issues: ['a', 'b'] },
      }),
    ]);
  });

  it('adds no event when it rejects or changes nothing', async () => {
    db.siteEvent.createMany.mockClear();
    db.evalSampleIssue.updateMany.mockResolvedValue({ count: 1 });
    await reviewIssues('v1', ['a'], 'rejected', 'staff@example.com');
    db.evalSampleIssue.findMany.mockResolvedValue([]);
    db.evalSampleIssue.updateMany.mockResolvedValue({ count: 0 });
    await reviewIssues('v1', ['a'], 'confirmed', 'staff@example.com');
    expect(db.siteEvent.createMany).not.toHaveBeenCalled();
  });
});
