import { Variants } from 'framer-motion';
import { ChartConfig, FilterItem, KPIConfig } from '../types/dashboard';

/**
 * Enterprise BI easing curves — smooth deceleration without bounce or overshoot.
 */
export const ENTERPRISE_EASE: [number, number, number, number] = [0.22, 1, 0.36, 1];
export const EXIT_EASE: [number, number, number, number] = [0.4, 0, 1, 1];
export const EMPHASIS_EASE: [number, number, number, number] = [0.25, 0.1, 0.25, 1];

/**
 * Component-level lifecycle variants (Create, Modify, Delete).
 * Strictly scoped to each individual component wrapper — never animates grids or pages.
 */
export const chartCreation: Variants = {
  initial: {
    opacity: 0,
    y: 14,
  },
  animate: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.34,
      ease: ENTERPRISE_EASE,
    },
  },
};

export const chartModification: Variants = {
  idle: {
    opacity: 1,
    y: 0,
  },
  modified: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.28,
      ease: EMPHASIS_EASE,
    },
  },
};

export const chartDeletion: Variants = {
  exit: {
    opacity: 0,
    scale: 0.95,
    transition: {
      duration: 0.22,
      ease: EXIT_EASE,
    },
  },
};

export const kpiCreation: Variants = {
  initial: {
    opacity: 0,
    scale: 0.94,
  },
  animate: {
    opacity: 1,
    scale: 1,
    transition: {
      duration: 0.3,
      ease: ENTERPRISE_EASE,
    },
  },
};

export const kpiModification: Variants = {
  idle: {
    opacity: 1,
    scale: 1,
  },
  modified: {
    opacity: 1,
    scale: 1,
    transition: {
      duration: 0.24,
      ease: EMPHASIS_EASE,
    },
  },
};

export const kpiDeletion: Variants = {
  exit: {
    opacity: 0,
    scale: 0.9,
    transition: {
      duration: 0.2,
      ease: EXIT_EASE,
    },
  },
};

export const slicerCreation: Variants = {
  initial: {
    opacity: 0,
    x: -10,
  },
  animate: {
    opacity: 1,
    x: 0,
    transition: {
      duration: 0.26,
      ease: ENTERPRISE_EASE,
    },
  },
};

export const slicerModification: Variants = {
  idle: {
    opacity: 1,
    x: 0,
  },
  modified: {
    opacity: 1,
    x: 0,
    transition: {
      duration: 0.22,
      ease: EMPHASIS_EASE,
    },
  },
};

export const slicerDeletion: Variants = {
  exit: {
    opacity: 0,
    scale: 0.92,
    transition: {
      duration: 0.18,
      ease: EXIT_EASE,
    },
  },
};

export const chartCardVariants: Variants = {
  initial: chartCreation.initial,
  animate: chartCreation.animate,
  modified: chartModification.modified,
  exit: chartDeletion.exit,
};

export const kpiCardVariants: Variants = {
  initial: kpiCreation.initial,
  animate: kpiCreation.animate,
  modified: kpiModification.modified,
  exit: kpiDeletion.exit,
};

export const slicerItemVariants: Variants = {
  initial: slicerCreation.initial,
  animate: slicerCreation.animate,
  modified: slicerModification.modified,
  exit: slicerDeletion.exit,
};

export const dropdownPopoverVariants: Variants = {
  initial: { opacity: 0, y: -5, scale: 0.98 },
  animate: {
    opacity: 1,
    y: 0,
    scale: 1,
    transition: { duration: 0.16, ease: ENTERPRISE_EASE },
  },
  exit: {
    opacity: 0,
    y: -4,
    scale: 0.98,
    transition: { duration: 0.12, ease: EXIT_EASE },
  },
};

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export type ChartUpdateKind =
  | 'none'
  | 'type'
  | 'title_only'
  | 'resize'
  | 'data'
  | 'style';

export function classifyChartUpdate(
  prev: ChartConfig | null,
  next: ChartConfig
): ChartUpdateKind {
  if (!prev) return 'none';

  const typeChanged = prev.chart_type !== next.chart_type;
  if (typeChanged) return 'type';

  const dataChanged =
    prev.x_col !== next.x_col ||
    prev.y_col !== next.y_col ||
    prev.color_col !== next.color_col ||
    prev.agg !== next.agg ||
    prev.top_n !== next.top_n ||
    prev.sort_order !== next.sort_order ||
    prev.time_group !== next.time_group ||
    prev.orientation !== next.orientation ||
    JSON.stringify(prev.filter_conditions || []) !== JSON.stringify(next.filter_conditions || []) ||
    JSON.stringify(prev.plotly_spec?.data || []) !== JSON.stringify(next.plotly_spec?.data || []);

  if (dataChanged) return 'data';

  const sizeChanged = prev.width !== next.width || prev.height !== next.height;
  if (sizeChanged) return 'resize';

  const stripTitle = (layoutObj?: Record<string, any>) => {
    if (!layoutObj) return {};
    const { title: _ignoredTitle, ...rest } = layoutObj;
    return rest;
  };

  const layoutOptsChanged =
    JSON.stringify(prev.layout_options || {}) !== JSON.stringify(next.layout_options || {}) ||
    JSON.stringify(stripTitle(prev.plotly_spec?.layout)) !==
      JSON.stringify(stripTitle(next.plotly_spec?.layout));

  if (layoutOptsChanged) return 'style';

  if (prev.title !== next.title) return 'title_only';

  return 'none';
}

export type KPIUpdateKind = 'none' | 'value' | 'title_only';

export function classifyKPIUpdate(
  prev: KPIConfig | null,
  next: KPIConfig
): KPIUpdateKind {
  if (!prev) return 'none';
  if (
    prev.value !== next.value ||
    prev.formatted_value !== next.formatted_value ||
    prev.prefix !== next.prefix ||
    prev.suffix !== next.suffix ||
    prev.agg !== next.agg ||
    prev.metric_col !== next.metric_col
  ) {
    return 'value';
  }
  if (prev.title !== next.title) {
    return 'title_only';
  }
  return 'none';
}

export type SlicerUpdateKind = 'none' | 'selection' | 'options';

export function classifySlicerUpdate(
  prev: FilterItem | null,
  next: FilterItem
): SlicerUpdateKind {
  if (!prev) return 'none';
  const prevVal = JSON.stringify(prev.current_value ?? null);
  const nextVal = JSON.stringify(next.current_value ?? null);
  if (prevVal !== nextVal) return 'selection';
  if (JSON.stringify(prev.options || []) !== JSON.stringify(next.options || [])) {
    return 'options';
  }
  return 'none';
}
