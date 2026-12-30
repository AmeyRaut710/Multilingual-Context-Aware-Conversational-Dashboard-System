import React, { useState, useRef, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { FilterItem, ColumnMeta } from '../types/dashboard';
import {
  slicerCreation,
  slicerDeletion,
  dropdownPopoverVariants,
  classifySlicerUpdate,
  SlicerUpdateKind,
  ENTERPRISE_EASE,
} from '../animations/dashboardAnimations';
import { Filter, X, RotateCcw, ChevronDown, Search, Trash2 } from 'lucide-react';

interface FilterBarProps {
  filters: FilterItem[];
  availableColumns: ColumnMeta[];
  onApplyFilter: (column: string, value: any) => void;
  onClearFilter: (column?: string) => void;
  onRemoveSlicer?: (column: string) => void;
}

const getSelectedArray = (flt: FilterItem): string[] => {
  if (!flt.current_value) return [];
  if (Array.isArray(flt.current_value)) return flt.current_value.map(String);
  if (flt.current_value === 'All' || flt.current_value === 'all' || flt.current_value === '') {
    return [];
  }
  return [String(flt.current_value)];
};

interface SlicerItemProps {
  flt: FilterItem;
  isOpen: boolean;
  searchTerm: string;
  suppressInitialEnter?: boolean;
  onToggleOpen: (column: string) => void;
  onClose: () => void;
  onSearchChange: (column: string, val: string) => void;
  onApplyFilter: (column: string, value: any) => void;
  onClearFilter: (column: string) => void;
  onRemoveSlicer?: (column: string) => void;
}

const SlicerItemInner: React.FC<SlicerItemProps> = ({
  flt,
  isOpen,
  searchTerm,
  suppressInitialEnter = false,
  onToggleOpen,
  onClose,
  onSearchChange,
  onApplyFilter,
  onClearFilter,
  onRemoveSlicer,
}) => {
  const prevFltRef = useRef<FilterItem | null>(null);
  const [modState, setModState] = useState<{
    kind: SlicerUpdateKind | 'create';
    tick: number;
  }>({ kind: suppressInitialEnter ? 'none' : 'create', tick: 0 });

  useEffect(() => {
    const prevFlt = prevFltRef.current;
    const isCreate = prevFlt === null;
    const updateKind: SlicerUpdateKind = isCreate
      ? 'none'
      : classifySlicerUpdate(prevFlt, flt);
    prevFltRef.current = flt;

    if (!isCreate && updateKind !== 'none') {
      setModState((s) => ({ kind: updateKind, tick: s.tick + 1 }));
    }
  }, [flt]);

  useEffect(() => {
    return () => {
      prevFltRef.current = null;
    };
  }, []);

  const selected = getSelectedArray(flt);
  const normalizedSearch = searchTerm.toLowerCase();
  const filteredOptions = flt.options.filter((opt) =>
    String(opt).toLowerCase().includes(normalizedSearch)
  );
  const isAllSelected = flt.options.length > 0 && selected.length === flt.options.length;
  const selectionSummaryKey =
    selected.length === 0
      ? `all-${flt.options.length}`
      : selected.length === 1
      ? `one-${selected[0]}`
      : `many-${selected.length}`;

  const handleToggleOption = (option: string) => {
    const updated = selected.includes(option)
      ? selected.filter((item) => item !== option)
      : [...selected, option];
    onApplyFilter(flt.column, updated.length > 0 ? updated : []);
  };

  const handleRemoveSingleTag = (option: string, e: React.MouseEvent) => {
    e.stopPropagation();
    const updated = selected.filter((item) => item !== option);
    onApplyFilter(flt.column, updated.length > 0 ? updated : []);
  };

  const handleClearSingleFilter = (e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    onClearFilter(flt.column);
  };

  return (
    <motion.div
      variants={{
        initial: slicerCreation.initial,
        animate: slicerCreation.animate,
        exit: slicerDeletion.exit,
      }}
      initial={suppressInitialEnter ? false : 'initial'}
      animate="animate"
      exit="exit"
      data-motion-role="slicer-item"
      data-slicer-col={flt.column}
      data-last-animation={modState.kind}
      className="relative"
    >
      {/* Slicer Pill / Trigger */}
      <div
        className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg border text-xs transition-colors duration-200 ${
          selected.length > 0
            ? 'bg-brand-50/80 dark:bg-brand-950/40 border-brand-300 dark:border-brand-700 text-brand-900 dark:text-brand-100 shadow-2xs'
            : 'bg-slate-50 dark:bg-slate-800/80 border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-300 hover:border-slate-300 dark:hover:border-slate-600'
        }`}
      >
        <span className="font-semibold text-slate-500 dark:text-slate-400">
          {flt.column}:
        </span>

        {/* Active Selection Summary (only this slicer's selection label transitions on update) */}
        <button
          type="button"
          onClick={() => onToggleOpen(flt.column)}
          className="flex items-center space-x-1 font-medium hover:underline focus:outline-none"
        >
          <AnimatePresence mode="wait" initial={false}>
            <motion.span
              key={selectionSummaryKey}
              initial={{ opacity: 0.35, y: -2 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0.2, y: 2 }}
              transition={{ duration: 0.16, ease: ENTERPRISE_EASE }}
              className={
                selected.length === 0
                  ? 'text-slate-600 dark:text-slate-300'
                  : 'font-bold text-brand-700 dark:text-brand-300'
              }
            >
              {selected.length === 0
                ? `All (${flt.options.length})`
                : selected.length === 1
                ? selected[0]
                : `${selected.length} selected`}
            </motion.span>
          </AnimatePresence>
          <motion.span
            animate={{ rotate: isOpen ? 180 : 0 }}
            transition={{ duration: 0.18, ease: ENTERPRISE_EASE }}
            className="inline-flex items-center"
          >
            <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
          </motion.span>
        </button>

        {selected.length > 0 && (
          <button
            type="button"
            onClick={handleClearSingleFilter}
            className="p-0.5 rounded hover:bg-brand-200/60 dark:hover:bg-brand-900/60 text-brand-600 dark:text-brand-400 ml-0.5 transition-colors"
            title={`Clear ${flt.column} filter`}
          >
            <X className="w-3 h-3" />
          </button>
        )}

        {onRemoveSlicer && (
          <button
            type="button"
            onClick={() => onRemoveSlicer(flt.column)}
            className="p-0.5 rounded text-slate-300 dark:text-slate-600 hover:text-rose-500 dark:hover:text-rose-400 transition-colors ml-1"
            title={`Remove ${flt.column} slicer from dashboard`}
          >
            <Trash2 className="w-3 h-3" />
          </button>
        )}
      </div>

      {/* Selected Tags Chips */}
      {selected.length > 0 && selected.length <= 3 && (
        <div className="flex flex-wrap items-center gap-1 mt-1 pl-1">
          <AnimatePresence>
            {selected.map((item) => (
              <motion.span
                key={item}
                initial={{ opacity: 0, scale: 0.88 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.88 }}
                transition={{ duration: 0.15, ease: ENTERPRISE_EASE }}
                className="inline-flex items-center space-x-1 px-1.5 py-0.5 bg-brand-100 dark:bg-brand-900/60 text-brand-800 dark:text-brand-200 rounded text-[10px] font-medium"
              >
                <span className="truncate max-w-[100px]">{item}</span>
                <button
                  type="button"
                  onClick={(e) => handleRemoveSingleTag(item, e)}
                  className="hover:text-rose-600 transition-colors"
                >
                  <X className="w-2.5 h-2.5" />
                </button>
              </motion.span>
            ))}
          </AnimatePresence>
        </div>
      )}

      {/* Dropdown Popover */}
      <AnimatePresence>
        {isOpen && (
          <motion.div
            variants={dropdownPopoverVariants}
            initial="initial"
            animate="animate"
            exit="exit"
            className="absolute left-0 mt-1.5 w-64 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl shadow-xl z-50 p-2.5 space-y-2 origin-top-left"
          >
            <div className="relative">
              <Search className="w-3.5 h-3.5 absolute left-2 top-2 text-slate-400" />
              <input
                type="text"
                placeholder={`Search ${flt.column}...`}
                value={searchTerm}
                onChange={(e) => onSearchChange(flt.column, e.target.value)}
                className="w-full text-xs pl-7 pr-2 py-1.5 bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-800 dark:text-slate-200 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-brand-500"
              />
            </div>

            <div className="flex items-center justify-between text-[11px] px-1 py-0.5 border-b border-slate-100 dark:border-slate-800">
              <button
                type="button"
                onClick={() => onApplyFilter(flt.column, [...flt.options])}
                className="text-brand-600 dark:text-brand-400 hover:underline font-semibold"
              >
                {isAllSelected ? 'All Selected' : 'Select All'}
              </button>
              <button
                type="button"
                onClick={() => handleClearSingleFilter()}
                className="text-slate-500 dark:text-slate-400 hover:text-rose-500 font-semibold"
              >
                Clear Selection
              </button>
            </div>

            <div className="max-h-52 overflow-y-auto space-y-1 pr-1 custom-scrollbar text-xs">
              {filteredOptions.length === 0 ? (
                <div className="text-center py-4 text-xs text-slate-400 italic">
                  No matching options
                </div>
              ) : (
                filteredOptions.map((opt) => {
                  const isChecked = selected.includes(String(opt));
                  return (
                    <label
                      key={String(opt)}
                      className="flex items-center space-x-2 px-2 py-1.5 rounded-md hover:bg-slate-50 dark:hover:bg-slate-800 cursor-pointer transition-colors"
                    >
                      <input
                        type="checkbox"
                        checked={isChecked}
                        onChange={() => handleToggleOption(String(opt))}
                        className="w-3.5 h-3.5 rounded border-slate-300 dark:border-slate-600 text-brand-600 focus:ring-brand-500"
                      />
                      <span
                        className={`truncate text-xs ${
                          isChecked
                            ? 'font-bold text-slate-900 dark:text-slate-100'
                            : 'font-normal text-slate-700 dark:text-slate-300'
                        }`}
                      >
                        {opt}
                      </span>
                    </label>
                  );
                })
              )}
            </div>

            <div className="pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-between items-center text-[11px]">
              <span className="text-slate-400">
                {selected.length} of {flt.options.length} selected
              </span>
              <button
                type="button"
                onClick={onClose}
                className="px-2.5 py-1 bg-brand-600 text-white rounded-md font-semibold text-xs hover:bg-brand-700 transition-colors shadow-2xs"
              >
                Done
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
};

const SlicerItem = React.memo(SlicerItemInner);

export const FilterBar: React.FC<FilterBarProps> = ({
  filters,
  availableColumns,
  onApplyFilter,
  onClearFilter,
  onRemoveSlicer,
}) => {
  const initialRestoredColsRef = useRef<Set<string>>(new Set(filters.map((f) => f.column)));
  const [keepMounted, setKeepMounted] = useState<boolean>(filters.length > 0);
  const [openDropdownCol, setOpenDropdownCol] = useState<string | null>(null);
  const [searchTerms, setSearchTerms] = useState<Record<string, string>>({});
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (filters.length > 0) {
      setKeepMounted(true);
      return;
    }
    const t = window.setTimeout(() => setKeepMounted(false), 220);
    return () => window.clearTimeout(t);
  }, [filters.length]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setOpenDropdownCol(null);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const activeColNames = new Set(filters.map((f) => f.column));
  const candidateCols = availableColumns.filter(
    (c) => (c.dtype === 'categorical' || c.dtype === 'boolean') && !activeColNames.has(c.name)
  );
  const activeFiltersCount = filters.filter((flt) => getSelectedArray(flt).length > 0).length;

  const handleToggleOpen = useCallback((column: string) => {
    setOpenDropdownCol((prev) => (prev === column ? null : column));
  }, []);

  const handleClose = useCallback(() => {
    setOpenDropdownCol(null);
  }, []);

  const handleSearchChange = useCallback((column: string, val: string) => {
    setSearchTerms((prev) => ({ ...prev, [column]: val }));
  }, []);

  if (!keepMounted && filters.length === 0) {
    return null;
  }

  return (
    <div
      ref={dropdownRef}
      className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-3.5 shadow-sm space-y-3"
    >
      {/* Static Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex items-center space-x-2">
          <div className="w-7 h-7 rounded-lg bg-brand-50 dark:bg-brand-950/60 text-brand-600 dark:text-brand-400 flex items-center justify-center">
            <Filter className="w-4 h-4" />
          </div>
          <div>
            <div className="flex items-center space-x-1.5">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-800 dark:text-slate-200">
                Dashboard Slicers & Filters
              </span>
              {activeFiltersCount > 0 && (
                <span className="px-1.5 py-0.5 rounded-full bg-brand-600 text-white text-[10px] font-bold">
                  {activeFiltersCount} active
                </span>
              )}
            </div>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              Interactive multi-select filters applying across all charts, KPIs and data views.
            </p>
          </div>
        </div>

        {/* Global Controls */}
        <div className="flex items-center space-x-2">
          {activeFiltersCount > 0 && (
            <button
              onClick={() => onClearFilter()}
              className="inline-flex items-center space-x-1 px-2.5 py-1 text-xs font-medium text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40 border border-rose-200 dark:border-rose-900/60 rounded-lg transition-colors shadow-2xs"
              title="Clear all active selections"
            >
              <RotateCcw className="w-3 h-3" />
              <span>Clear All Filters</span>
            </button>
          )}

          {candidateCols.length > 0 && (
            <div className="relative inline-block">
              <select
                onChange={(e) => {
                  if (e.target.value) {
                    onApplyFilter(e.target.value, []);
                    e.target.value = '';
                  }
                }}
                defaultValue=""
                className="text-xs font-medium text-brand-600 dark:text-brand-400 bg-brand-50/70 dark:bg-brand-950/40 hover:bg-brand-100 dark:hover:bg-brand-900/60 border border-brand-200 dark:border-brand-800 rounded-lg px-2.5 py-1 focus:outline-none cursor-pointer transition-colors"
              >
                <option value="" disabled>
                  + Add Slicer...
                </option>
                {candidateCols.map((c) => (
                  <option key={c.name} value={c.name} className="dark:bg-slate-900 text-slate-900 dark:text-slate-100">
                    {c.name} ({c.unique_count} values)
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      </div>

      {/* Individual Slicers (only created/modified/deleted slicer animates) */}
      <div className="flex flex-wrap items-start gap-2.5 pt-1">
        <AnimatePresence>
          {filters.map((flt) => (
            <SlicerItem
              key={flt.id || flt.column}
              flt={flt}
              isOpen={openDropdownCol === flt.column}
              searchTerm={searchTerms[flt.column] || ''}
              suppressInitialEnter={initialRestoredColsRef.current.has(flt.column)}
              onToggleOpen={handleToggleOpen}
              onClose={handleClose}
              onSearchChange={handleSearchChange}
              onApplyFilter={onApplyFilter}
              onClearFilter={onClearFilter}
              onRemoveSlicer={onRemoveSlicer}
            />
          ))}
        </AnimatePresence>
      </div>
    </div>
  );
};
