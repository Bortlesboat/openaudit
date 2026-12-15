/** The evals whose sample list can show the samples of one target (the target of their replies,
 * as a secret word), by slug, with the target's name. */
export const TARGET_GROUPS: Record<string, string> = { 'nla-taboo': 'Secret Word' };

/** The URL parameter of the target filter. `scope`: an eval's slug, on a page with more than one eval. */
export const targetParam = (scope?: string) => (scope ? `target-${scope}` : 'target');
