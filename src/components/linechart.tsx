"use client";

import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Tooltip,
  Legend,
  Filler,
  ChartOptions,
  ChartData,
} from "chart.js";
import { Line } from "react-chartjs-2";

ChartJS.register(
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Tooltip,
  Legend,
  Filler
);

export interface LineChartDataset {
  label: string;
  data: number[];
  borderColor: string;
  backgroundColor: string;
}

interface LineChartProps {
  title: string;
  subtitle?: string;
  labels: string[];
  datasets: LineChartDataset[];
  value?: string;
  unit?: string;
  yMax?: number;
}

const LineChart = ({
  title,
  subtitle,
  labels,
  datasets,
  value,
  unit,
  yMax,
}: LineChartProps) => {
  const hasData = labels.length > 0 && datasets.some((ds) => ds.data.length > 0);

  const data: ChartData<"line"> = {
    labels,
    datasets: datasets.map((ds) => ({
      label: ds.label,
      data: ds.data,
      borderColor: ds.borderColor,
      backgroundColor: ds.backgroundColor,
      pointBackgroundColor: ds.borderColor,
      pointBorderColor: "#0f172a",
      pointHoverBackgroundColor: "#f8fafc",
      pointHoverBorderColor: ds.borderColor,
      borderWidth: 2,
      pointRadius: labels.length === 1 ? 4 : 2,
      pointHoverRadius: 6,
      tension: 0.35,
      fill: true,
    })),
  };

  const options: ChartOptions<"line"> = {
    responsive: true,
    maintainAspectRatio: false,
    interaction: {
      mode: "index",
      intersect: false,
    },
    plugins: {
      legend: {
        display: datasets.length > 1,
        position: "bottom",
        labels: {
          color: "#cbd5e1",
          boxWidth: 8,
          boxHeight: 8,
          usePointStyle: true,
          pointStyle: "circle",
          padding: 14,
          font: {
            size: 11,
          },
        },
      },
      tooltip: {
        backgroundColor: "#0f172a",
        borderColor: "#334155",
        borderWidth: 1,
        titleColor: "#e2e8f0",
        bodyColor: "#cbd5e1",
        padding: 10,
        usePointStyle: true,
        boxWidth: 8,
        boxHeight: 8,
      },
    },
    scales: {
      y: {
        beginAtZero: true,
        max: yMax,
        border: {
          display: false,
        },
        grid: {
          color: "rgba(148, 163, 184, 0.1)",
        },
        ticks: {
          color: "#94a3b8",
          padding: 6,
          maxTicksLimit: 5,
          font: {
            size: 10,
          },
        },
      },
      x: {
        border: {
          display: false,
        },
        grid: {
          display: false,
        },
        ticks: {
          color: "#94a3b8",
          maxRotation: 0,
          autoSkip: true,
          maxTicksLimit: 5,
          font: {
            size: 10,
          },
        },
      },
    },
  };

  return (
    <div className="flex flex-col rounded-2xl border border-slate-800/80 bg-slate-900/60 p-4 shadow-lg shadow-black/20">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold text-slate-100">
            {title}
          </h3>
          {subtitle && (
            <p className="mt-0.5 truncate text-xs text-slate-500">
              {subtitle}
            </p>
          )}
        </div>
        {value !== undefined && (
          <div className="shrink-0 text-right">
            <span className="font-mono text-base font-semibold tracking-tight text-white">
              {value}
            </span>
            {unit && (
              <span className="ml-1 text-xs font-medium text-slate-400">
                {unit}
              </span>
            )}
          </div>
        )}
      </div>

      <div
        role="img"
        aria-label={`${title} trend chart`}
        className="relative h-44 w-full"
      >
        {hasData ? (
          <Line data={data} options={options} />
        ) : (
          <div className="flex h-full items-center justify-center rounded-xl border border-dashed border-slate-800 text-xs text-slate-500">
            Waiting for samples…
          </div>
        )}
      </div>
    </div>
  );
};

export default LineChart;
