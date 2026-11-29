import { describe, expect, it } from "vitest";

import {
  type DataSource, type DataTable, formatCell, maskConnection, picksFrom, summarize, toggleColumn, visibility,
} from "@/lib/data";

const table = (over: Partial<DataTable> = {}): DataTable => ({
  id: "t1", source_id: "s1", sql_name: "orders", original_name: "orders", enabled: true, row_count: 10,
  columns: [
    { name: "id", original: "id", type: "integer", allowed: true },
    { name: "card", original: "Card", type: "text", allowed: false },
  ],
  ...over,
});

describe("data helpers", () => {
  it("describes what queries can see", () => {
    expect(visibility(table())).toBe("1 of 2 columns visible");
    expect(visibility(table({ enabled: false }))).toBe("hidden from queries");
    expect(visibility(table({ columns: [table().columns[0]] }))).toBe("all 1 columns visible");
  });

  it("summarizes sources counting only queryable rows", () => {
    const source = (tables: DataTable[]): DataSource => ({
      id: "s", knowledge_base_id: "k", name: "n", kind: "upload", connection_hint: null, status: "ready",
      error_code: null, error_message: null, synced_at: null, tables,
    });
    expect(summarize([])).toBe("No tables yet.");
    expect(summarize([source([table(), table({ id: "t2", enabled: false, row_count: 5 })])]))
      .toBe("1 source, 1 of 2 tables queryable, 10 rows");
  });

  it("formats cells", () => {
    expect(formatCell(null)).toBe("NULL");
    expect(formatCell(3.5)).toBe("3.5");
    expect(formatCell("x".repeat(10), 5)).toBe("xxxx…");
  });

  it("masks passwords in connection strings", () => {
    expect(maskConnection("postgresql://ro:s3cr3t@db.example:5432/sales")).toBe("postgresql://ro:•••@db.example:5432/sales");
    expect(maskConnection("host=db user=ro password=s3cr3t dbname=x")).toBe("host=db user=ro password=••• dbname=x");
    expect(maskConnection("postgresql://ro@db/sales")).toBe("postgresql://ro@db/sales");
  });

  it("builds import picks from checked columns only, in table order", () => {
    const discovered = [
      { schema: "shop", table: "orders", columns: [{ name: "id", type: "integer" }, { name: "card", type: "text" }, { name: "total", type: "numeric" }] },
      { schema: "shop", table: "salaries", columns: [{ name: "pay", type: "integer" }] },
    ];
    expect(picksFrom(discovered, { "shop.orders": new Set(["total", "id"]), "shop.salaries": new Set() }))
      .toEqual([{ schema: "shop", table: "orders", columns: ["id", "total"] }]);
  });

  it("toggles one column", () => {
    expect(toggleColumn(table(), "card")).toEqual({ columns: { card: true } });
    expect(toggleColumn(table(), "id")).toEqual({ columns: { id: false } });
  });
});
