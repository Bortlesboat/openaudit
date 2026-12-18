import { NEXT_PUBLIC_URL, SITE_NAME } from '@/lib/env';
import { siteFeed } from '@/lib/server/site-events';
import { entryLabel } from '@/lib/site-events';

// The home page's Latest Updates as an RSS feed, newest first. Public catalog data only.

export const dynamic = 'force-dynamic';

const ITEMS = 50;

const esc = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;');

const abs = (href: string) => new URL(href, NEXT_PUBLIC_URL).toString();

export async function GET() {
  const entries = (await siteFeed()).slice(0, ITEMS);
  const items = entries.map((e) => {
    const title = `${entryLabel(e)}: ${e.title}${e.version ? ` (Version ${e.version})` : ''}`;
    const text = [e.text, e.by && `By ${e.by}`, e.foundBy && `Found by ${e.foundBy}`].filter(Boolean).join('\n\n');
    return [
      '<item>',
      `<title>${esc(title)}</title>`,
      `<link>${esc(abs(e.href))}</link>`,
      `<guid isPermaLink="false">${esc(e.key)}</guid>`,
      `<pubDate>${new Date(`${e.date}T00:00:00Z`).toUTCString()}</pubDate>`,
      `<category>${esc(entryLabel(e))}</category>`,
      text ? `<description>${esc(text)}</description>` : '',
      '</item>',
    ].join('');
  });
  const body = `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
<title>${esc(`${SITE_NAME} Updates`)}</title>
<link>${esc(abs('/'))}</link>
<description>New model evaluation runs, evaluations, methods and leaders on ${esc(SITE_NAME)}.</description>
<language>en-us</language>
<atom:link href="${esc(abs('/rss.xml'))}" rel="self" type="application/rss+xml"/>
${items.join('\n')}
</channel>
</rss>
`;
  return new Response(body, {
    headers: { 'Content-Type': 'application/rss+xml; charset=utf-8', 'Cache-Control': 'public, max-age=300' },
  });
}
