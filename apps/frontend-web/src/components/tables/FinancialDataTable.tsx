import { Fragment, type ReactNode } from "react";
import { useReadingChoice } from "@/components/shared/ReadingSurface";
import { flexRender, type RowData, type SortingState } from "@tanstack/react-table";
import {
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useLegacyTable,
  type LegacyColumnDef,
} from "@tanstack/react-table/legacy";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import { Button, StateNotice } from "../ui/primitives";

export type FinancialColumnDef<TData extends RowData, TValue = unknown> = LegacyColumnDef<TData, TValue>;

export interface FinancialDataTableProps<TData extends RowData> {
  data: TData[];
  columns: FinancialColumnDef<TData, unknown>[];
  searchPlaceholder?: string;
  pageSize?: number;
  isLoading?: boolean;
  isError?: boolean;
  errorMessage?: string;
  emptyTitle?: string;
  onRetry?: () => void;
  rowDetail?: (item: TData) => ReactNode;
  toolbar?: ReactNode;
}

/** Unified TanStack Table wrapper for CME chains, market odds, trade reviews, and audit logs. */
export function FinancialDataTable<TData extends RowData>({
  data,
  columns,
  searchPlaceholder = "筛选关键字…",
  pageSize = 20,
  isLoading = false,
  isError = false,
  errorMessage,
  emptyTitle = "暂无符合条件的数据",
  onRetry,
  rowDetail,
  toolbar,
}: FinancialDataTableProps<TData>) {
  const [sorting, setSorting] = useReadingChoice<SortingState>("table-sort", []);
  const [globalFilter, setGlobalFilter] = useReadingChoice("table-search", "");

  const table = useLegacyTable<TData>({
    data,
    columns,
    state: { sorting, globalFilter },
    onSortingChange: next => setSorting(typeof next === "function" ? next(sorting) : next),
    onGlobalFilterChange: next => setGlobalFilter(typeof next === "function" ? next(globalFilter) : next),
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: { pagination: { pageIndex: 0, pageSize } },
  });

  if (isLoading) {
    return <StateNotice kind="loading" title="正在加载表格数据…" />;
  }
  if (isError) {
    return (
      <StateNotice
        kind="error"
        title="表格数据加载失败"
        message={errorMessage}
        onRetry={onRetry}
      />
    );
  }

  const rows = table.getRowModel().rows;

  return (
    <div>
      <div className="v338-table-toolbar">
        {toolbar}
        <input
          type="search"
          className="v338-table-search"
          value={globalFilter}
          onChange={(e) => setGlobalFilter(e.target.value)}
          placeholder={searchPlaceholder}
          aria-label={searchPlaceholder}
        />
        <span className="text-[11.5px] text-[var(--ink-muted)] font-mono">
          共 {table.getFilteredRowModel().rows.length} 条
        </span>
      </div>

      {rows.length === 0 ? (
        <StateNotice kind="empty" title={emptyTitle} />
      ) : (
        <>
          <div className="v338-table-wrap">
            <table className="v338-table">
              <thead>
                {table.getHeaderGroups().map((headerGroup) => (
                  <tr key={headerGroup.id}>
                    {headerGroup.headers.map((header) => {
                      const canSort = header.column.getCanSort();
                      const sorted = header.column.getIsSorted();
                      const ariaSort = !canSort ? undefined : sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none";
                      return (
                        <th key={header.id} scope="col" aria-sort={ariaSort}>
                          {header.isPlaceholder ? null : canSort ? (
                            <button
                              type="button"
                              className="inline-flex items-center gap-1 bg-transparent border-0 p-0 text-inherit font-inherit cursor-pointer hover:text-[var(--ink-1)]"
                              onClick={header.column.getToggleSortingHandler()}
                            >
                              {flexRender(header.column.columnDef.header, header.getContext())}
                              {sorted === "asc" ? (
                                <ArrowUp size={12} aria-hidden="true" />
                              ) : sorted === "desc" ? (
                                <ArrowDown size={12} aria-hidden="true" />
                              ) : (
                                <ArrowUpDown size={12} aria-hidden="true" className="opacity-50" />
                              )}
                            </button>
                          ) : (
                            flexRender(header.column.columnDef.header, header.getContext())
                          )}
                        </th>
                      );
                    })}
                  </tr>
                ))}
              </thead>
              <tbody>
                {rows.map(row => {
                  const cells = row.getVisibleCells();
                  const detail = rowDetail?.(row.original);
                  return <Fragment key={row.id}>
                    <tr>
                      {cells.map(cell => <td key={cell.id} data-column={cell.column.id}>
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </td>)}
                    </tr>
                    {detail && <tr className="v338-table-detail"><td colSpan={cells.length}>{detail}</td></tr>}
                  </Fragment>;
                })}
              </tbody>
            </table>
          </div>

          {table.getPageCount() > 1 ? (
            <div className="v338-table-pagination">
              <span>
                第 {table.getState().pagination.pageIndex + 1} / {table.getPageCount()} 页
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  onClick={() => table.previousPage()}
                  disabled={!table.getCanPreviousPage()}
                >
                  上一页
                </Button>
                <Button
                  size="sm"
                  onClick={() => table.nextPage()}
                  disabled={!table.getCanNextPage()}
                >
                  下一页
                </Button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
