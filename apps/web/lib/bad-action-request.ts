// Errors React throws while decoding a Server Action body that a client sent malformed, such as a
// scanner probing an action with a crafted payload. Next answers these with a 500; they say nothing
// about our code, so instrumentation.ts does not send them to Sentry.
const DECODE_ERRORS = new Set([
  'Invalid reference.',
  'Connection closed.',
  'Already initialized stream.',
  'Already initialized typed array.',
  'Referenced Blob is not a Blob.',
  'Reply finished with incomplete file part.',
  'Unexpected end of form',
  'Malformed part header',
  'Multipart: Boundary not found',
]);

/** True for an error from decoding a malformed Server Action request body. */
export function isBadActionRequest(error: unknown, routeType: string | undefined): boolean {
  return routeType === 'action' && error instanceof Error && DECODE_ERRORS.has(error.message);
}
