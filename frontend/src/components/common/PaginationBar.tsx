import { ChevronLeft, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import type { PaginationMeta } from "@/types/api";

interface PaginationBarProps {
  pagination: PaginationMeta | undefined;
  pageSize: number;
  onPageChange: (nextPage: number) => void;
  onPageSizeChange: (nextPageSize: number) => void;
  itemLabel?: string;
}

export function PaginationBar({
  pagination,
  pageSize,
  onPageChange,
  onPageSizeChange,
  itemLabel = "records",
}: PaginationBarProps) {
  const totalItems = pagination?.total_items ?? 0;
  const page = pagination?.page ?? 1;
  const totalPages = pagination?.total_pages ?? 0;
  const hasPrev = Boolean(pagination?.has_previous);
  const hasNext = Boolean(pagination?.has_next);

  const start = totalItems === 0 ? 0 : (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, totalItems);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-3 text-xs text-muted-foreground">
      <div>
        {totalItems === 0
          ? `0 ${itemLabel}`
          : `Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${totalItems.toLocaleString()} ${itemLabel}`}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <label className="inline-flex items-center gap-1.5">
          <span>Rows</span>
          <Select
            aria-label={`Page size for ${itemLabel}`}
            className="h-8 w-20 text-xs"
            value={String(pageSize)}
            onChange={(e) => onPageSizeChange(Number(e.target.value))}
          >
            <option value="25">25</option>
            <option value="50">50</option>
            <option value="100">100</option>
            <option value="500">500</option>
          </Select>
        </label>
        <div className="flex items-center gap-1.5">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={!hasPrev}
            onClick={() => onPageChange(Math.max(1, page - 1))}
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            Previous
          </Button>
          <span className="px-2 font-mono text-foreground">
            Page {totalPages === 0 ? 0 : page} of {totalPages}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={!hasNext}
            onClick={() => onPageChange(page + 1)}
          >
            Next
            <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
    </div>
  );
}
