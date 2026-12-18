import { isBadActionRequest } from '@/lib/bad-action-request';
import * as Sentry from '@sentry/nextjs';
import type { Instrumentation } from 'next';

// Next calls this for errors in Server Components, route handlers and the proxy. Only the Worker
// (worker.ts) starts a Sentry client; with no client, nothing is sent. Malformed Server Action
// bodies (lib/bad-action-request.ts) are left out.
export const onRequestError: Instrumentation.onRequestError = (error, request, context) => {
  if (isBadActionRequest(error, context.routeType)) return;
  return Sentry.captureRequestError(error, request, context);
};
