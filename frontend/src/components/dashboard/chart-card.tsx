"use client";

import { useState } from "react";
import { BarChart3, Table2 } from "lucide-react";

import { Button } from "@/components/ui/button";

export type TableData = { columns: string[]; rows: (string | number)[][] };

/** Card with a title, a chart/table toggle (the table view is the accessible text alternative).
 *  Without `table` there is nothing to tabulate, and no toggle. */
export function ChartCard({
  title,
  description,
  table,
  children,
  className,
}: {
  title: string;
  description?: string;
  table?: TableData;
  children: React.ReactNode;
  className?: string;
}) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={`viz-root rounded-lg border bg-[var(--viz-surface)] p-4 text-[var(--viz-ink)] shadow-[0_1px_2px_0_rgb(0_0_0/0.03)] ${className ?? ""}`}>
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
          <h2 className="section-title">{title}</h2>
          {description && <p className="text-xs text-[var(--viz-ink-2)]">{description}</p>}
        </div>
        {table && (
          <Button
            variant="ghost"
            size="icon"
            className="size-11 text-muted-foreground md:size-8"
            aria-pressed={asTable}
            aria-label={asTable ? `Show ${title} as chart` : `Show ${title} as table`}
            onClick={() => setAsTable((v) => !v)}
          >
            {asTable ? <BarChart3 /> : <Table2 />}
          </Button>
        )}
      </div>
      {table && asTable ? (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-[var(--viz-ink-2)]">
                {table.columns.map((c) => (
                  <th key={c} className="py-1.5 pr-4 font-medium">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((r, i) => (
                <tr key={i} className="border-b last:border-0">
                  {r.map((cell, j) => (
                    <td key={j} className="py-1.5 pr-4 tabular-nums">
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        children
      )}
    </section>
  );
}

export function ChartTooltip({ title, lines }: { title: string; lines: string[] }) {
  return (
    <div className="rounded-lg border bg-popover px-3 py-2 text-xs text-popover-foreground shadow-md">
      <div className="font-medium">{title}</div>
      {lines.map((l) => (
        <div key={l} className="text-muted-foreground">
          {l}
        </div>
      ))}
    </div>
  );
}
