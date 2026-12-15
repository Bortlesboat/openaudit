import { NEXT_PUBLIC_NEURONPEDIA_URL } from '@/lib/env';

/** The look of a note below an item of the "Interpretability" menu. */
export const NOTE = 'px-2 pb-1.5 pl-8 text-[11px]';

/** The page that a new tab shows while Neuronpedia runs a tool on a transcript. */
const loaderHtml = (tool: 'J-Lens' | 'NLA', label: string) =>
  `<!doctype html><meta charset="utf-8"><title>Opening ${tool}&hellip;</title>` +
  '<style>body{font-family:system-ui,sans-serif;color:#334155;display:flex;flex-direction:column;align-items:center;' +
  'justify-content:center;gap:12px;height:100vh;margin:0}div{width:28px;height:28px;border:3px solid #cbd5e1;' +
  'border-top-color:#0369a1;border-radius:50%;animation:s 1s linear infinite}p{margin:0;font-size:14px}' +
  'small{color:#64748b}@keyframes s{to{transform:rotate(360deg)}}</style>' +
  `<div></div><p>Opening ${tool} on ${label.replace(/[&<>]/g, '')}&hellip;</p>` +
  `<small>Neuronpedia reads the transcript with ${tool === 'NLA' ? 'an NLA' : tool}. This can take up to a minute.</small>`;

export const JLENS_SHARE_URL = `${NEXT_PUBLIC_NEURONPEDIA_URL}/api/lens/share`;
const NLA_SHARE_URL = `${NEXT_PUBLIC_NEURONPEDIA_URL}/api/nla/share`;

/** Opens a tab with a loading page, which posts the share itself and stays until Neuronpedia
 * replies. False if the browser blocks the tab. */
export function postInTab(tool: 'J-Lens' | 'NLA', label: string, share: string): boolean {
  const tab = window.open('', '_blank');
  if (!tab) return false;
  const doc = tab.document;
  doc.write(loaderHtml(tool, label));
  doc.close();
  const form = doc.createElement('form');
  form.method = 'post';
  form.action = tool === 'NLA' ? NLA_SHARE_URL : JLENS_SHARE_URL;
  const input = doc.createElement('input');
  input.type = 'hidden';
  input.name = 'share';
  input.value = share;
  form.append(input);
  doc.body.append(form);
  form.submit();
  tab.opener = null;
  return true;
}
