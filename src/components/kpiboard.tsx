"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ComponentType,
} from "react";
import {
  AlertTriangle,
  ChartColumn,
  CheckCheck,
  Clock,
  Gauge,
  RefreshCw,
  Target,
  TrainFront,
  TrendingUp,
} from "lucide-react";
import LineChart from "@/components/linechart";
import { getKpis, KpiSnapshot } from "@/lib/api";

const COLORS = {
  sky: {
    borderColor: "#38bdf8",
    backgroundColor: "rgba(56, 189, 248, 0.14)",
  },
  violet: {
    borderColor: "#a78bfa",
    backgroundColor: "rgba(167, 139, 250, 0.14)",
  },
  amber: {
    borderColor: "#fb923c",
    backgroundColor: "rgba(251, 146, 60, 0.14)",
  },
  emerald: {
    borderColor: "#34d399",
    backgroundColor: "rgba(52, 211, 153, 0.14)",
  },
  cyan: {
    borderColor: "#22d3ee",
    backgroundColor: "rgba(34, 211, 238, 0.14)",
  },
  red: {
    borderColor: "#f87171",
    backgroundColor: "rgba(248, 113, 113, 0.14)",
  },
  blue: {
    borderColor: "#60a5fa",
    backgroundColor: "rgba(96, 165, 250, 0.14)",
  },
};

type NumericKpiKey =
  | "active_trains"
  | "block_utilization_pct"
  | "average_delay_min"
  | "punctuality_pct"
  | "throughput_trains_per_hour";

interface StatCard {
  label: string;
  value: string;
  unit: string;
  hint: string;
  icon: ComponentType<{ className?: string }>;
  iconClass: string;
  barClass: string;
}

const formatClock = (date: Date) =>
  date.toLocaleTimeString("en-GB", { hour12: false });

const formatValue = (value: number | undefined, digits = 1) =>
  value === undefined ? "—" : value.toFixed(digits);

export default function KpiBoard() {
  const [history, setHistory] = useState<KpiSnapshot[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const loadKpis = useCallback(async () => {
    try {
      const res = await getKpis();
      setHistory(res.history);
      setError(null);
      setLastUpdated(formatClock(new Date()));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load KPIs");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadKpis();
    const interval = setInterval(loadKpis, 5000);
    return () => clearInterval(interval);
  }, [loadKpis]);

  const handleRefresh = () => {
    setRefreshing(true);
    void loadKpis();
  };

  const labels = useMemo(
    () => history.map((snapshot) => snapshot.ts),
    [history]
  );

  const advisoryDatasets = useMemo(
    () => [
      {
        label: "HIGH",
        data: history.map((s) => s.advisories.HIGH),
        ...COLORS.red,
      },
      {
        label: "MEDIUM",
        data: history.map((s) => s.advisories.MEDIUM),
        ...COLORS.amber,
      },
      {
        label: "LOW",
        data: history.map((s) => s.advisories.LOW),
        ...COLORS.blue,
      },
    ],
    [history]
  );

  if (loading) {
    return (
      <div
        aria-busy="true"
        className="min-h-full bg-slate-950 p-4 text-slate-100 md:p-5"
      >
        <span className="sr-only">Loading KPIs…</span>
        <div className="mx-auto flex max-w-[1600px] animate-pulse flex-col gap-4">
          <div className="flex items-center gap-3">
            <div className="h-10 w-10 rounded-xl bg-slate-800" />
            <div className="space-y-2">
              <div className="h-5 w-40 rounded bg-slate-800" />
              <div className="h-3 w-64 rounded bg-slate-800/70" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            {Array.from({ length: 6 }).map((_, i) => (
              <div
                key={i}
                className="h-28 rounded-2xl border border-slate-800/80 bg-slate-900/60"
              />
            ))}
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 3 }).map((_, i) => (
              <div
                key={i}
                className="h-60 rounded-2xl border border-slate-800/80 bg-slate-900/60"
              />
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (error && history.length === 0) {
    return (
      <div className="flex min-h-full items-center justify-center bg-slate-950 p-4 text-slate-100">
        <div className="w-full max-w-md rounded-2xl border border-red-500/20 bg-slate-900/70 p-6 text-center shadow-xl shadow-black/20">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-red-500/10 text-red-400">
            <AlertTriangle className="h-6 w-6" />
          </div>
          <h1 className="mt-4 text-lg font-semibold text-white">
            Couldn&apos;t load KPIs
          </h1>
          <p className="mt-1 text-sm text-slate-400">{error}</p>
          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing}
            className="mt-4 inline-flex items-center gap-2 rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw
              className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`}
            />
            Retry
          </button>
        </div>
      </div>
    );
  }

  const latest = history.length > 0 ? history[history.length - 1] : null;
  const series = (key: NumericKpiKey) =>
    history.map((snapshot) => snapshot[key]);
  const advisoryCount = latest
    ? latest.advisories.HIGH +
      latest.advisories.MEDIUM +
      latest.advisories.LOW
    : 0;

  const stats: StatCard[] = [
    {
      label: "Active Trains",
      value: latest ? String(latest.active_trains) : "—",
      unit: "trains",
      hint: "Currently on the network",
      icon: TrainFront,
      iconClass: "border-sky-500/20 bg-sky-500/10 text-sky-300",
      barClass: "from-sky-400/80 via-sky-400/30 to-transparent",
    },
    {
      label: "Block Utilization",
      value: formatValue(latest?.block_utilization_pct),
      unit: "%",
      hint: "Track blocks currently occupied",
      icon: Gauge,
      iconClass: "border-violet-500/20 bg-violet-500/10 text-violet-300",
      barClass: "from-violet-400/80 via-violet-400/30 to-transparent",
    },
    {
      label: "Avg Delay",
      value: formatValue(latest?.average_delay_min),
      unit: "min",
      hint: "Across scheduled services",
      icon: Clock,
      iconClass: "border-orange-500/20 bg-orange-500/10 text-orange-300",
      barClass: "from-orange-400/80 via-orange-400/30 to-transparent",
    },
    {
      label: "Punctuality",
      value: formatValue(latest?.punctuality_pct),
      unit: "%",
      hint: "Services running on time",
      icon: Target,
      iconClass: "border-emerald-500/20 bg-emerald-500/10 text-emerald-300",
      barClass: "from-emerald-400/80 via-emerald-400/30 to-transparent",
    },
    {
      label: "Throughput",
      value: formatValue(latest?.throughput_trains_per_hour),
      unit: "trains/h",
      hint: "Completed per hour",
      icon: TrendingUp,
      iconClass: "border-cyan-500/20 bg-cyan-500/10 text-cyan-300",
      barClass: "from-cyan-400/80 via-cyan-400/30 to-transparent",
    },
    {
      label: "Controller Actions",
      value: latest ? String(latest.actions.accept) : "—",
      unit: "accepted",
      hint: latest
        ? `${latest.actions.dismiss} dismissed · ${latest.actions.total} total`
        : "Advisory responses",
      icon: CheckCheck,
      iconClass: "border-indigo-500/20 bg-indigo-500/10 text-indigo-300",
      barClass: "from-indigo-400/80 via-indigo-400/30 to-transparent",
    },
  ];

  const hasRefreshError = Boolean(error);

  return (
    <div className="min-h-full bg-slate-950 p-4 text-slate-100 md:p-5">
      <div className="mx-auto flex max-w-[1600px] flex-col gap-4">
        <header className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-sky-500/20 bg-sky-500/10 text-sky-400">
              <ChartColumn className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-tight text-white md:text-2xl">
                KPI Dashboard
              </h1>
              <p className="text-xs text-slate-400 md:text-sm">
                Live operational health across trains, blocks and advisories
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium ${
                hasRefreshError
                  ? "border-amber-500/20 bg-amber-500/10 text-amber-300"
                  : "border-emerald-500/20 bg-emerald-500/10 text-emerald-300"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  hasRefreshError
                    ? "bg-amber-400"
                    : "animate-pulse bg-emerald-400"
                }`}
              />
              {hasRefreshError ? "Reconnecting" : "Live"}
            </span>
            {lastUpdated && (
              <span className="text-xs text-slate-500">
                Updated {lastUpdated}
              </span>
            )}
            <button
              type="button"
              onClick={handleRefresh}
              disabled={refreshing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-slate-500 hover:text-white disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              />
              Refresh
            </button>
          </div>
        </header>

        {error && history.length > 0 && (
          <div className="flex items-center gap-2 rounded-xl border border-amber-500/20 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>
              Failed to refresh live KPIs: {error}. Showing the last successful
              snapshot.
            </span>
          </div>
        )}

        <section
          aria-label="Key performance indicators"
          className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6"
        >
          {stats.map((stat) => {
            const Icon = stat.icon;
            return (
              <article
                key={stat.label}
                className="group relative overflow-hidden rounded-2xl border border-slate-800/80 bg-slate-900/60 p-4 shadow-lg shadow-black/20 transition-colors hover:border-slate-700"
              >
                <div
                  className={`absolute inset-x-0 top-0 h-px bg-gradient-to-r ${stat.barClass}`}
                />
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500">
                      {stat.label}
                    </p>
                    <p className="mt-2 flex items-baseline gap-1.5">
                      <span className="font-mono text-2xl font-semibold tracking-tight text-white">
                        {stat.value}
                      </span>
                      <span className="text-[11px] font-medium text-slate-400">
                        {stat.unit}
                      </span>
                    </p>
                  </div>
                  <div
                    className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border ${stat.iconClass}`}
                  >
                    <Icon className="h-4 w-4" />
                  </div>
                </div>
                <p
                  className="mt-3 truncate text-[11px] text-slate-500"
                  title={stat.hint}
                >
                  {stat.hint}
                </p>
              </article>
            );
          })}
        </section>

        <section className="flex flex-col gap-3">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-white">
                Operational Trends
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Rolling live history · {history.length}{" "}
                {history.length === 1 ? "sample" : "samples"}
              </p>
            </div>
            <span className="hidden items-center gap-1.5 text-[11px] text-slate-500 sm:inline-flex">
              <span className="h-1 w-1 rounded-full bg-sky-400" />
              Auto-refreshes every 5s
            </span>
          </div>

          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            <LineChart
              title="Active Trains"
              subtitle="Live trains currently in the section"
              labels={labels}
              value={latest ? String(latest.active_trains) : undefined}
              unit="trains"
              datasets={[
                {
                  label: "Trains",
                  data: series("active_trains"),
                  ...COLORS.sky,
                },
              ]}
            />
            <LineChart
              title="Block Utilization"
              subtitle="Share of blocks currently occupied"
              labels={labels}
              value={
                latest ? formatValue(latest.block_utilization_pct) : undefined
              }
              unit="%"
              yMax={100}
              datasets={[
                {
                  label: "% occupied",
                  data: series("block_utilization_pct"),
                  ...COLORS.violet,
                },
              ]}
            />
            <LineChart
              title="Average Delay"
              subtitle="Mean predicted delay across services"
              labels={labels}
              value={latest ? formatValue(latest.average_delay_min) : undefined}
              unit="min"
              datasets={[
                {
                  label: "Minutes",
                  data: series("average_delay_min"),
                  ...COLORS.amber,
                },
              ]}
            />
            <LineChart
              title="Punctuality"
              subtitle="Services running on time"
              labels={labels}
              value={latest ? formatValue(latest.punctuality_pct) : undefined}
              unit="%"
              yMax={100}
              datasets={[
                {
                  label: "% on time",
                  data: series("punctuality_pct"),
                  ...COLORS.emerald,
                },
              ]}
            />
            <LineChart
              title="Throughput"
              subtitle="Completed trains per hour"
              labels={labels}
              value={
                latest
                  ? formatValue(latest.throughput_trains_per_hour)
                  : undefined
              }
              unit="trains/h"
              datasets={[
                {
                  label: "Trains / hour",
                  data: series("throughput_trains_per_hour"),
                  ...COLORS.cyan,
                },
              ]}
            />
            <LineChart
              title="Advisories by Priority"
              subtitle="Active recommendations by severity"
              labels={labels}
              value={latest ? String(advisoryCount) : undefined}
              unit="active"
              datasets={advisoryDatasets}
            />
          </div>
        </section>
      </div>
    </div>
  );
}
