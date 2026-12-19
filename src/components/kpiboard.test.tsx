import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import KpiBoard from "./kpiboard";
import type { KpiSnapshot } from "@/lib/api";

const getKpis = vi.fn();

vi.mock("@/lib/api", () => ({
  getKpis: (...args: unknown[]) => getKpis(...args),
}));

vi.mock("@/components/linechart", () => ({
  default: ({
    title,
    labels,
    value,
  }: {
    title: string;
    labels: string[];
    value?: string;
  }) => (
    <div
      data-testid="line-chart"
      data-chart-title={title}
      data-points={labels.length}
    >
      {title}
      {value ? ` (${value})` : ""}
    </div>
  ),
}));

const snapshot = (overrides: Partial<KpiSnapshot> = {}): KpiSnapshot => ({
  ts: "12:00:00",
  active_trains: 15,
  block_utilization_pct: 62.5,
  average_delay_min: 0.9,
  punctuality_pct: 78.7,
  throughput_trains_per_hour: 5.8,
  advisories: { HIGH: 1, MEDIUM: 8, LOW: 0 },
  actions: { accept: 2, dismiss: 1, total: 51 },
  ...overrides,
});

describe("KpiBoard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders summary cards and trend charts from the latest snapshot", async () => {
    getKpis.mockResolvedValue({
      history: [
        snapshot({ ts: "12:00:00", active_trains: 12 }),
        snapshot({
          ts: "12:00:05",
          active_trains: 16,
          advisories: { HIGH: 2, MEDIUM: 8, LOW: 1 },
        }),
      ],
    });

    render(<KpiBoard />);

    expect(
      await screen.findByRole("heading", { name: "KPI Dashboard" })
    ).toBeInTheDocument();
    expect(screen.getByText("Active Trains")).toBeInTheDocument();
    expect(screen.getByText("16")).toBeInTheDocument();
    expect(screen.getByText("62.5")).toBeInTheDocument();
    expect(screen.getByText("0.9")).toBeInTheDocument();
    expect(screen.getByText("78.7")).toBeInTheDocument();
    expect(screen.getByText("5.8")).toBeInTheDocument();
    expect(screen.getByText("1 dismissed · 51 total")).toBeInTheDocument();
    expect(screen.getByText("Rolling live history · 2 samples")).toBeInTheDocument();

    const charts = screen.getAllByTestId("line-chart");
    expect(charts).toHaveLength(6);
    expect(charts.map((c) => c.getAttribute("data-chart-title"))).toEqual([
      "Active Trains",
      "Block Utilization",
      "Average Delay",
      "Punctuality",
      "Throughput",
      "Advisories by Priority",
    ]);
    expect(charts.every((c) => c.getAttribute("data-points") === "2")).toBe(
      true
    );
    expect(screen.getByText("Advisories by Priority (11)")).toBeInTheDocument();
  });

  it("shows an error state and recovers on retry", async () => {
    getKpis.mockRejectedValueOnce(new Error("KPI service unavailable"));
    const user = userEvent.setup();

    render(<KpiBoard />);

    expect(
      await screen.findByRole("heading", { name: "Couldn't load KPIs" })
    ).toBeInTheDocument();
    expect(screen.getByText("KPI service unavailable")).toBeInTheDocument();

    getKpis.mockResolvedValue({ history: [snapshot()] });
    await user.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => {
      expect(screen.getByText("Active Trains")).toBeInTheDocument();
    });
    expect(screen.queryByText("KPI service unavailable")).not.toBeInTheDocument();
  });

  it("keeps the last snapshot visible when a refresh fails", async () => {
    getKpis.mockResolvedValueOnce({ history: [snapshot()] });
    const user = userEvent.setup();

    render(<KpiBoard />);
    expect(await screen.findByText("15")).toBeInTheDocument();

    getKpis.mockRejectedValueOnce(new Error("temporary outage"));
    await user.click(screen.getByRole("button", { name: /refresh/i }));

    expect(
      await screen.findByText(/temporary outage/i)
    ).toBeInTheDocument();
    expect(screen.getByText("Reconnecting")).toBeInTheDocument();
    expect(screen.getByText("15")).toBeInTheDocument();
  });
});
