import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { ChartConfig } from '../types/dashboard';
import {
  chartCreation,
  chartDeletion,
  classifyChartUpdate,
  ChartUpdateKind,
  ENTERPRISE_EASE,
  prefersReducedMotion,
} from '../animations/dashboardAnimations';
import { Trash2, Maximize2, Minimize2, ChevronDown } from 'lucide-react';

interface ChartCardProps {
  chart: ChartConfig;
  isSelected: boolean;
  darkMode: boolean;
  suppressInitialEnter?: boolean;
  onSelect: (chartId: string) => void;
  onDelete: (chartId: string) => void;
  onUpdateType: (chartId: string, newType: string) => void;
  onToggleWidth: (chartId: string) => void;
}

declare global {
  interface Window {
    Plotly: any;
  }
}

const CHART_TYPES = [
  { value: 'bar', label: 'Bar' },
  { value: 'horizontal_bar', label: 'Horizontal Bar' },
  { value: 'line', label: 'Line' },
  { value: 'pie', label: 'Pie' },
  { value: 'donut', label: 'Donut' },
  { value: 'scatter', label: 'Scatter' },
  { value: 'area', label: 'Area' },
  { value: 'histogram', label: 'Histogram' },
  { value: 'box', label: 'Box Plot' },
];

function animateBarsGrow(container: HTMLElement, isHorizontal: boolean) {
  const bars = container.querySelectorAll<SVGPathElement>('.bars .point path');
  bars.forEach((bar, idx) => {
    const delay = Math.min(idx * 24, 180);
    bar.style.opacity = '0';
    bar.style.transformBox = 'fill-box';
    bar.style.transformOrigin = isHorizontal ? 'left center' : 'center bottom';
    bar.style.transform = isHorizontal ? 'scaleX(0.06)' : 'scaleY(0.06)';
    bar.style.transition = `transform 420ms cubic-bezier(0.22, 1, 0.36, 1) ${delay}ms, opacity 220ms ease ${delay}ms`;
    requestAnimationFrame(() => {
      bar.style.opacity = '1';
      bar.style.transform = isHorizontal ? 'scaleX(1)' : 'scaleY(1)';
    });
    window.setTimeout(() => {
      bar.style.transition = '';
      bar.style.transform = '';
      bar.style.transformOrigin = '';
      bar.style.transformBox = '';
      bar.style.opacity = '';
    }, 520 + delay);
  });
}

function animateSvgPathsDraw(container: HTMLElement) {
  const lines = container.querySelectorAll<SVGPathElement>('.scatterlayer .trace .js-line');
  lines.forEach((path, idx) => {
    if (typeof path.getTotalLength !== 'function') return;
    const len = path.getTotalLength();
    if (!Number.isFinite(len) || len <= 0) return;
    path.style.strokeDasharray = `${len}`;
    path.style.strokeDashoffset = `${len}`;
    path.style.transition = 'none';
    path.getBoundingClientRect();
    path.style.transition = `stroke-dashoffset 520ms cubic-bezier(0.22, 1, 0.36, 1) ${idx * 60}ms`;
    path.style.strokeDashoffset = '0';
    window.setTimeout(() => {
      path.style.strokeDasharray = '';
      path.style.strokeDashoffset = '';
      path.style.transition = '';
    }, 640 + idx * 60);
  });

  const fills = container.querySelectorAll<SVGPathElement>('.scatterlayer .trace .js-fill');
  fills.forEach((fill) => {
    fill.style.opacity = '0';
    fill.style.transition = 'opacity 360ms cubic-bezier(0.22, 1, 0.36, 1) 180ms';
    requestAnimationFrame(() => {
      fill.style.opacity = '1';
    });
    window.setTimeout(() => {
      fill.style.transition = '';
      fill.style.opacity = '';
    }, 580);
  });

  const pts = container.querySelectorAll<SVGElement>('.scatterlayer .trace .points .point');
  pts.forEach((pt, idx) => {
    pt.style.opacity = '0';
    pt.style.transition = `opacity 260ms cubic-bezier(0.22, 1, 0.36, 1) ${Math.min(idx * 18, 220)}ms`;
    requestAnimationFrame(() => {
      pt.style.opacity = '1';
    });
    window.setTimeout(() => {
      pt.style.transition = '';
      pt.style.opacity = '';
    }, 520);
  });
}

function animatePieSlicesReveal(container: HTMLElement) {
  const slices = container.querySelectorAll<SVGPathElement>('.pielayer .slice path.surface');
  slices.forEach((slice, idx) => {
    slice.style.opacity = '0';
    slice.style.transformOrigin = 'center';
    slice.style.transformBox = 'fill-box';
    slice.style.transform = 'scale(0.92)';
    slice.style.transition = `opacity 360ms cubic-bezier(0.22, 1, 0.36, 1) ${Math.min(idx * 45, 270)}ms, transform 380ms cubic-bezier(0.22, 1, 0.36, 1) ${Math.min(idx * 45, 270)}ms`;
    requestAnimationFrame(() => {
      slice.style.opacity = '1';
      slice.style.transform = 'scale(1)';
    });
    window.setTimeout(() => {
      slice.style.transition = '';
      slice.style.transform = '';
      slice.style.transformOrigin = '';
      slice.style.transformBox = '';
      slice.style.opacity = '';
    }, 700);
  });
}

const ChartCardInner: React.FC<ChartCardProps> = ({
  chart,
  isSelected,
  darkMode,
  suppressInitialEnter = false,
  onSelect,
  onDelete,
  onUpdateType,
  onToggleWidth,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const prevChartRef = useRef<ChartConfig | null>(null);
  const prevDarkModeRef = useRef<boolean>(darkMode);
  const isFirstMountRef = useRef<boolean>(true);
  const morphTimerRef = useRef<number | null>(null);

  const [isCreatedPlot, setIsCreatedPlot] = useState<boolean>(!suppressInitialEnter);
  const [modState, setModState] = useState<{
    kind: ChartUpdateKind | 'create';
    tick: number;
    isPlotTransitioning: boolean;
  }>({
    kind: suppressInitialEnter ? 'none' : 'create',
    tick: 0,
    isPlotTransitioning: false,
  });

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !window.Plotly) return;

    // Verify Plotly is actually attached to DOM (protects React 18 StrictMode simulated unmount/remount)
    const plotlyMounted = Boolean((el as any)?._fullLayout);
    const prevChart = prevChartRef.current;
    const isCreate = isFirstMountRef.current || prevChart === null || !plotlyMounted;
    const updateKind: ChartUpdateKind = isCreate
      ? 'none'
      : classifyChartUpdate(prevChart, chart);
    const themeChangedOnly =
      !isCreate && prevDarkModeRef.current !== darkMode && updateKind === 'none';

    prevChartRef.current = chart;
    prevDarkModeRef.current = darkMode;
    isFirstMountRef.current = false;

    // Unchanged chart when sibling components are added/modified/deleted: do zero work & zero animation
    if (!isCreate && updateKind === 'none' && !themeChangedOnly) {
      return;
    }

    const reduced = prefersReducedMotion();
    const spec = chart.plotly_spec || {};
    const data = spec.data || [];
    const baseMargin = spec.layout?.margin || {};
    const chartHeight = chart.height || spec.layout?.height;

    const layout = {
      ...(spec.layout || {}),
      title: undefined,
      autosize: true,
      ...(chartHeight ? { height: chartHeight } : {}),
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: 'rgba(0,0,0,0)',
      font: {
        family: 'Inter, system-ui, sans-serif',
        color: darkMode ? '#cbd5e1' : '#1e293b',
      },
      xaxis: {
        ...(spec.layout?.xaxis || {}),
        automargin: true,
        gridcolor: darkMode ? '#1e293b' : '#f1f5f9',
        zerolinecolor: darkMode ? '#334155' : '#e2e8f0',
        tickfont: { color: darkMode ? '#94a3b8' : '#64748b' },
      },
      yaxis: {
        ...(spec.layout?.yaxis || {}),
        automargin: true,
        gridcolor: darkMode ? '#1e293b' : '#f1f5f9',
        zerolinecolor: darkMode ? '#334155' : '#e2e8f0',
        tickfont: { color: darkMode ? '#94a3b8' : '#64748b' },
      },
      margin: {
        l: baseMargin.l ?? 55,
        r: baseMargin.r ?? 25,
        t: Math.min(baseMargin.t ?? 30, 36),
        b: baseMargin.b ?? 60,
      },
    };

    const config = {
      responsive: true,
      displayModeBar: false,
      displaylogo: false,
    };

    // Title change: animate ONLY the chart title element inside the card, never redraw Plotly
    if (updateKind === 'title_only' && !themeChangedOnly) {
      setModState((s) => ({ kind: 'title_only', tick: s.tick + 1, isPlotTransitioning: false }));
      return;
    }

    // Resize: smoothly fit Plotly to new card dimensions without redrawing data from scratch
    if (updateKind === 'resize' && !themeChangedOnly) {
      setModState((s) => ({ kind: 'resize', tick: s.tick + 1, isPlotTransitioning: false }));
      window.Plotly.relayout(el, {
        autosize: true,
        ...(chartHeight ? { height: chartHeight } : {}),
      }).catch(() => {});
      const t = window.setTimeout(() => {
        if (containerRef.current && window.Plotly) {
          window.Plotly.Plots.resize(containerRef.current);
        }
      }, 280);
      return () => window.clearTimeout(t);
    }

    if (isCreate) {
      const shouldAnimatePlot = !suppressInitialEnter && !reduced;
      setIsCreatedPlot(shouldAnimatePlot);
      window.Plotly.react(el, data, layout, config).then(() => {
        if (!shouldAnimatePlot || !containerRef.current) return;
        if (
          chart.chart_type === 'bar' ||
          chart.chart_type === 'horizontal_bar' ||
          chart.chart_type === 'histogram' ||
          chart.chart_type === 'stacked_bar' ||
          chart.chart_type === 'grouped_bar'
        ) {
          animateBarsGrow(containerRef.current, chart.chart_type === 'horizontal_bar');
        } else if (chart.chart_type === 'line' || chart.chart_type === 'area') {
          animateSvgPathsDraw(containerRef.current);
        } else if (chart.chart_type === 'pie' || chart.chart_type === 'donut') {
          animatePieSlicesReveal(containerRef.current);
        }
      });
      return;
    }

    // Targeted modification of THIS chart only
    setIsCreatedPlot(false);
    if (morphTimerRef.current) {
      window.clearTimeout(morphTimerRef.current);
    }

    const prevData = prevChart?.plotly_spec?.data || [];
    const sameCategoryAxis =
      prevData.length === data.length &&
      prevData.every((t: any, idx: number) => {
        const nt = data[idx];
        return (
          t?.type === nt?.type &&
          JSON.stringify(t?.x || []) === JSON.stringify(nt?.x || [])
        );
      });

    const canPlotlyAnimate =
      !reduced &&
      updateKind === 'data' &&
      !themeChangedOnly &&
      sameCategoryAxis &&
      ['bar', 'line', 'area', 'scatter'].includes(chart.chart_type);

    if (updateKind !== 'none') {
      const shouldCrossfade = !reduced && !canPlotlyAnimate && (updateKind === 'type' || updateKind === 'data');
      setModState((s) => ({
        kind: updateKind,
        tick: s.tick + 1,
        isPlotTransitioning: shouldCrossfade,
      }));
      if (shouldCrossfade) {
        morphTimerRef.current = window.setTimeout(() => {
          setModState((s) => ({ ...s, isPlotTransitioning: false }));
        }, 280);
      }
    }

    if (canPlotlyAnimate) {
      window.Plotly.animate(
        el,
        { data, layout },
        {
          transition: { duration: 360, easing: 'cubic-in-out' },
          frame: { duration: 360, redraw: true },
        }
      ).catch(() => {
        if (containerRef.current && window.Plotly) {
          window.Plotly.react(containerRef.current, data, layout, config);
        }
      });
    } else {
      window.Plotly.react(el, data, layout, config);
    }
  }, [chart, darkMode, suppressInitialEnter]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const handleResize = () => {
      if (containerRef.current && window.Plotly) {
        window.Plotly.Plots.resize(containerRef.current);
      }
    };

    window.addEventListener('resize', handleResize);
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => {
        handleResize();
      });
      ro.observe(el);
    }

    return () => {
      window.removeEventListener('resize', handleResize);
      ro?.disconnect();
    };
  }, []);

  // Purge Plotly cleanly after AnimatePresence completes exit animation (or StrictMode simulated unmount)
  useEffect(() => {
    return () => {
      if (morphTimerRef.current) {
        window.clearTimeout(morphTimerRef.current);
      }
      isFirstMountRef.current = true;
      prevChartRef.current = null;
      if (containerRef.current && window.Plotly?.purge) {
        try {
          window.Plotly.purge(containerRef.current);
        } catch {
          // Ignore detached DOM cleanup error
        }
      }
    };
  }, []);

  return (
    <motion.div
      variants={{
        initial: chartCreation.initial,
        animate: chartCreation.animate,
        exit: chartDeletion.exit,
      }}
      initial={suppressInitialEnter ? false : 'initial'}
      animate="animate"
      exit="exit"
      data-motion-role="chart-card"
      data-chart-id={chart.id}
      data-last-animation={modState.kind}
      onClick={() => onSelect(chart.id)}
      className={`relative bg-white dark:bg-slate-900 border rounded-xl p-4 shadow-sm hover:shadow-md transition-colors flex flex-col cursor-pointer ${
        isSelected
          ? 'border-brand-500 ring-2 ring-brand-500/20 dark:ring-brand-500/30'
          : 'border-slate-200 dark:border-slate-800'
      } ${chart.width === 'full' ? 'col-span-1 lg:col-span-2' : 'col-span-1'}`}
    >
      {/* Header & Controls */}
      <div className="flex items-start justify-between gap-2 mb-2 pb-2 border-b border-slate-100 dark:border-slate-800">
        <div
          className={`flex-1 ${
            chart.layout_options?.title_align === 'center'
              ? 'text-center'
              : chart.layout_options?.title_align === 'right'
              ? 'text-right'
              : 'text-left'
          }`}
        >
          <div className="flex items-center space-x-2">
            <AnimatePresence mode="wait" initial={false}>
              <motion.h4
                key={chart.title}
                initial={{ opacity: 0.3, y: -3 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0.2, y: 3 }}
                transition={{ duration: 0.22, ease: ENTERPRISE_EASE }}
                className="text-sm font-bold text-slate-900 dark:text-white leading-tight"
              >
                {chart.title}
              </motion.h4>
            </AnimatePresence>
            {isSelected && (
              <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-brand-100 dark:bg-brand-950 text-brand-700 dark:text-brand-300">
                Selected
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-1 text-xs text-slate-400 dark:text-slate-500">
            {chart.x_col && <span>X: {chart.x_col}</span>}
            {chart.x_col && chart.y_col && <span>•</span>}
            {chart.y_col && (
              <span>
                Y: {chart.y_col} ({chart.agg || 'sum'})
              </span>
            )}
            {chart.top_n && <span>• Top {chart.top_n}</span>}
            {chart.filter_conditions && chart.filter_conditions.length > 0 && (
              <span className="px-1.5 py-0.5 rounded bg-indigo-50 dark:bg-indigo-950 text-indigo-600 dark:text-indigo-300 font-medium">
                {chart.filter_conditions
                  .map((fc: any) => `${fc.column}: ${(fc.values || []).join(', ')}`)
                  .join(' | ')}
              </span>
            )}
          </div>
        </div>

        {/* Toolbar */}
        <div className="flex items-center space-x-1" onClick={(e) => e.stopPropagation()}>
          <div className="relative inline-block">
            <select
              value={chart.chart_type}
              onChange={(e) => onUpdateType(chart.id, e.target.value)}
              className="text-xs bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border border-slate-200 dark:border-slate-700 rounded-lg px-2 py-1 pr-6 focus:outline-none appearance-none cursor-pointer"
            >
              {CHART_TYPES.map((t) => (
                <option key={t.value} value={t.value} className="dark:bg-slate-900">
                  {t.label}
                </option>
              ))}
            </select>
            <ChevronDown className="w-3 h-3 text-slate-400 absolute right-1.5 top-2 pointer-events-none" />
          </div>

          <button
            onClick={() => onToggleWidth(chart.id)}
            className="p-1.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
            title={chart.width === 'full' ? 'Collapse to half width' : 'Expand to full width'}
          >
            {chart.width === 'full' ? (
              <Minimize2 className="w-3.5 h-3.5" />
            ) : (
              <Maximize2 className="w-3.5 h-3.5" />
            )}
          </button>

          <button
            onClick={() => onDelete(chart.id)}
            className="p-1.5 text-slate-400 hover:text-rose-500 rounded-lg hover:bg-rose-50 dark:hover:bg-rose-950/30 transition-colors"
            title="Delete visualization"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Plotly Chart Container */}
      <motion.div
        animate={modState.isPlotTransitioning ? { opacity: [0.35, 1] } : { opacity: 1 }}
        transition={{ duration: 0.26, ease: ENTERPRISE_EASE }}
        ref={containerRef}
        className={`w-full flex-1 transition-[min-height] duration-300 ease-out ${
          isCreatedPlot ? 'bi-plotly-create' : ''
        }`}
        style={{ minHeight: `${chart.height || 340}px` }}
      />
    </motion.div>
  );
};

export const ChartCard = React.memo(ChartCardInner);
