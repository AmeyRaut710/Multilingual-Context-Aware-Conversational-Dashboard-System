import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { KPIConfig } from '../types/dashboard';
import {
  kpiCreation,
  kpiDeletion,
  classifyKPIUpdate,
  KPIUpdateKind,
  ENTERPRISE_EASE,
  prefersReducedMotion,
} from '../animations/dashboardAnimations';
import { Trash2, Hash, DollarSign } from 'lucide-react';

interface KPISectionProps {
  kpis: KPIConfig[];
  onDeleteKPI: (kpiId: string) => void;
  onQuickKPI: (metric: string, agg: string) => void;
  availableMetrics: string[];
}

function formatAnimatedKpiValue(
  current: number,
  start: number,
  end: number,
  targetFormatted: string
): string {
  if (start === 0 && targetFormatted.endsWith('M')) {
    return `${(current / 1_000_000).toFixed(2)}M`;
  }
  if (start === 0 && targetFormatted.endsWith('K')) {
    return `${(current / 1_000).toFixed(2)}K`;
  }
  const abs = Math.abs(current);
  if (abs >= 1_000_000 || (targetFormatted.endsWith('M') && Math.abs(end) >= 1_000_000 && abs >= 500_000)) {
    return `${(current / 1_000_000).toFixed(2)}M`;
  }
  if (abs >= 1_000 || (targetFormatted.endsWith('K') && Math.abs(end) >= 1_000 && abs >= 500)) {
    return `${(current / 1_000).toFixed(2)}K`;
  }
  if (targetFormatted.includes('.')) {
    return current.toLocaleString('en-US', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }
  return Math.round(current).toLocaleString('en-US');
}

interface KPICardProps {
  kpi: KPIConfig;
  suppressInitialEnter?: boolean;
  onDeleteKPI: (kpiId: string) => void;
}

const KPICardInner: React.FC<KPICardProps> = ({
  kpi,
  suppressInitialEnter = false,
  onDeleteKPI,
}) => {
  const prevKpiRef = useRef<KPIConfig | null>(null);
  const currentNumRef = useRef<number>(suppressInitialEnter ? Number(kpi.value) || 0 : 0);
  const rafRef = useRef<number | null>(null);

  const [displayFormatted, setDisplayFormatted] = useState<string>(() =>
    suppressInitialEnter || prefersReducedMotion() ? kpi.formatted_value : '0'
  );
  const [isValueUpdating, setIsValueUpdating] = useState<boolean>(false);
  const [modState, setModState] = useState<{
    kind: KPIUpdateKind | 'create';
    tick: number;
  }>({ kind: suppressInitialEnter ? 'none' : 'create', tick: 0 });

  useEffect(() => {
    const prevKpi = prevKpiRef.current;
    const isCreate = prevKpi === null;
    const updateKind: KPIUpdateKind = isCreate ? 'none' : classifyKPIUpdate(prevKpi, kpi);
    prevKpiRef.current = kpi;

    // Unchanged KPI when other components change: do nothing
    if (!isCreate && updateKind === 'none') {
      return;
    }

    const reduced = prefersReducedMotion();
    const targetVal = Number(kpi.value) || 0;

    if (updateKind === 'title_only') {
      setModState((s) => ({ kind: 'title_only', tick: s.tick + 1 }));
      return;
    }

    if (!isCreate && updateKind === 'value') {
      setModState((s) => ({ kind: 'value', tick: s.tick + 1 }));
    }

    if (reduced || (isCreate && suppressInitialEnter)) {
      currentNumRef.current = targetVal;
      setDisplayFormatted(kpi.formatted_value);
      return;
    }

    const startVal = isCreate ? 0 : currentNumRef.current;
    const duration = isCreate ? 440 : 380;
    const startTime = performance.now();

    if (!isCreate) {
      setIsValueUpdating(true);
    }

    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
    }

    const step = (now: number) => {
      const elapsed = now - startTime;
      const t = Math.min(elapsed / duration, 1);
      const eased = 1 - Math.pow(1 - t, 3);
      const interpolated = startVal + (targetVal - startVal) * eased;
      currentNumRef.current = interpolated;

      if (t < 1) {
        setDisplayFormatted(
          formatAnimatedKpiValue(interpolated, startVal, targetVal, kpi.formatted_value)
        );
        rafRef.current = requestAnimationFrame(step);
      } else {
        currentNumRef.current = targetVal;
        setDisplayFormatted(kpi.formatted_value);
        setIsValueUpdating(false);
        rafRef.current = null;
      }
    };

    rafRef.current = requestAnimationFrame(step);

    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [kpi, suppressInitialEnter]);

  // Reset ref on unmount so React 18 StrictMode remounts complete the count-up cleanly
  useEffect(() => {
    return () => {
      prevKpiRef.current = null;
    };
  }, []);

  const isCurrency =
    kpi.prefix === '₹' ||
    kpi.prefix === '$' ||
    kpi.metric_col.toLowerCase().includes('sales') ||
    kpi.metric_col.toLowerCase().includes('profit') ||
    kpi.metric_col.toLowerCase().includes('revenue');

  return (
    <motion.div
      variants={{
        initial: kpiCreation.initial,
        animate: kpiCreation.animate,
        exit: kpiDeletion.exit,
      }}
      initial={suppressInitialEnter ? false : 'initial'}
      animate="animate"
      exit="exit"
      data-motion-role="kpi-card"
      data-kpi-id={kpi.id}
      data-last-animation={modState.kind}
      className="group relative bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-xl p-5 shadow-sm hover:shadow-md transition-colors border-l-4 border-l-brand-600"
    >
      <div className="flex items-center justify-between">
        <AnimatePresence mode="wait" initial={false}>
          <motion.span
            key={kpi.title}
            initial={{ opacity: 0.35, y: -2 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0.2, y: 2 }}
            transition={{ duration: 0.2, ease: ENTERPRISE_EASE }}
            className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400 truncate max-w-[80%]"
          >
            {kpi.title}
          </motion.span>
        </AnimatePresence>
        <button
          onClick={() => onDeleteKPI(kpi.id)}
          className="opacity-0 group-hover:opacity-100 p-1 text-slate-400 hover:text-rose-500 rounded transition-opacity"
          title="Delete KPI"
        >
          <Trash2 className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="mt-2 flex items-baseline justify-between">
        <div
          className={`text-2xl sm:text-3xl font-extrabold tracking-tight transition-colors duration-300 ${
            isValueUpdating
              ? 'text-brand-600 dark:text-brand-400'
              : 'text-slate-900 dark:text-white'
          }`}
        >
          {kpi.prefix}
          {displayFormatted}
          {kpi.suffix}
        </div>
        <span className="inline-flex items-center text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-400 uppercase">
          {kpi.agg}
        </span>
      </div>

      <div className="mt-2 flex items-center text-xs text-slate-400 dark:text-slate-500">
        {isCurrency ? (
          <DollarSign className="w-3.5 h-3.5 mr-1 text-emerald-500" />
        ) : (
          <Hash className="w-3.5 h-3.5 mr-1 text-brand-500" />
        )}
        <span className="truncate">Metric: {kpi.metric_col}</span>
      </div>
    </motion.div>
  );
};

const KPICard = React.memo(KPICardInner);

export const KPISection: React.FC<KPISectionProps> = ({ kpis, onDeleteKPI }) => {
  const initialRestoredIdsRef = useRef<Set<string>>(new Set(kpis.map((k) => k.id)));
  const [keepMounted, setKeepMounted] = useState<boolean>(kpis.length > 0);

  useEffect(() => {
    if (kpis.length > 0) {
      setKeepMounted(true);
      return;
    }
    const t = window.setTimeout(() => setKeepMounted(false), 240);
    return () => window.clearTimeout(t);
  }, [kpis.length]);

  if (!keepMounted && kpis.length === 0) {
    return null;
  }

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
      <AnimatePresence>
        {kpis.map((kpi) => (
          <KPICard
            key={kpi.id}
            kpi={kpi}
            suppressInitialEnter={initialRestoredIdsRef.current.has(kpi.id)}
            onDeleteKPI={onDeleteKPI}
          />
        ))}
      </AnimatePresence>
    </div>
  );
};
