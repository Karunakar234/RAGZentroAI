/** The SQL behind a query result (v0.11), shown verbatim. */
export function SqlBlock({ sql, label }: { sql: string; label: string }) {
  return (
    <pre aria-label={label} className="mt-1 overflow-x-auto whitespace-pre-wrap break-words rounded-lg bg-glass-strong p-2 font-mono text-[11px]">
      {sql}
    </pre>
  );
}
