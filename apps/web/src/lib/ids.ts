const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID.test(value);
}

export function invalidId(what: string): Response {
  return Response.json({ type: "about:blank", title: `Invalid ${what} id`, status: 400 }, { status: 400 });
}
