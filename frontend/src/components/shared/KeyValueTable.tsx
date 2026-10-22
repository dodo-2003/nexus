/**
 * KeyValueTable.tsx: a two-column table for "label: value" facts (hardware profile, recipe).
 * Serves: all modules. Connects: used by Hardware, Adapters and Training pages.
 */
import type { ReactNode } from "react";

interface KeyValueTableProps {
  rows: Array<{ label: string; value: ReactNode }>;
}

/** Compact key/value rows. */
export function KeyValueTable({ rows }: KeyValueTableProps) {
  return (
    <table className="w-full text-sm">
      <tbody>
        {rows.map(({ label, value }) => (
          <tr key={label} className="border-b last:border-0">
            <th className="w-48 py-1.5 pr-4 text-left font-medium text-muted-foreground">
              {label}
            </th>
            <td className="py-1.5">{value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
