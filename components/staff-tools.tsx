import type { LucideIcon } from "lucide-react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import "./staff-tools.css";

export function QueueTabs({items, value, choose}: {
  items: [string, string, number, LucideIcon][];
  value: string;
  choose: (id: string) => void;
}) {
  return <div className="staff-queue" role="group" aria-label="Quick filters">
    {items.map(([id,label,count,Icon]) => (
      <button type="button" key={id} aria-pressed={value === id} onClick={() => choose(id)}>
        <span><Icon size={16} aria-hidden="true"/>{label}</span>
        <strong>{count.toLocaleString()}</strong>
      </button>
    ))}
  </div>;
}

export const pageSize = 20;
export function Pager({page, count, change}: {page: number; count: number; change: (n: number) => void}) {
  if (count <= pageSize) return null;
  return <div className="staff-pager">
    <span aria-live="polite">{page * pageSize + 1}–{Math.min(count,(page+1)*pageSize)} of {count}</span>
    <button type="button" aria-label="Previous page" disabled={!page} onClick={() => change(page-1)}><ChevronLeft size={17}/></button>
    <button type="button" aria-label="Next page" disabled={(page+1)*pageSize>=count} onClick={() => change(page+1)}><ChevronRight size={17}/></button>
  </div>;
}

export function stamp(seconds?: number | null) {
  return seconds ? new Date(seconds * 1000).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"}) : "—";
}
