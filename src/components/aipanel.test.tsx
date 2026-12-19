import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import AIRecommendationPanel from "./aipanel";
import type { Advisory } from "@/lib/api";

const getAdvisories = vi.fn();

vi.mock("@/lib/api", () => ({
  getAdvisories: (...args: unknown[]) => getAdvisories(...args),
}));

const advisory: Advisory = {
  id: "advisory-1",
  title: "Hold Lower-Priority Train",
  priority: "HIGH",
  location: "ST_A1_BC",
  duration: "Ongoing",
  description: "Multiple trains competing for block ST_A1_BC",
  affected_trains: ["T1", "T2"],
  strategies: ["PRIORITY_ORDER", "HOLD_LOWER_PRIORITY"],
  section_id: "A",
  section_name: "Section A (CCG-VR)",
};

describe("AIRecommendationPanel", () => {
  beforeEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders advisories as information only without accept or reject actions", async () => {
    getAdvisories.mockResolvedValue({ advisories: [advisory] });

    render(<AIRecommendationPanel />);

    await waitFor(() => {
      expect(screen.getByText(advisory.title)).toBeInTheDocument();
    });
    expect(screen.getByText(advisory.description)).toBeInTheDocument();
    expect(screen.getByText("Section A (CCG-VR)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /accept/i })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /dismiss|reject/i })
    ).not.toBeInTheDocument();
  });

  it("refreshes advisories and removes cards once a train leaves the section", async () => {
    const originalError = console.error;
    console.error = (...args: unknown[]) => {
      if (typeof args[0] === "string" && /not wrapped in act/.test(args[0])) {
        return;
      }
      originalError(...args);
    };

    try {
      vi.useFakeTimers();
      getAdvisories
        .mockResolvedValueOnce({ advisories: [advisory] })
        .mockResolvedValue({ advisories: [] });

      render(<AIRecommendationPanel />);
      await vi.waitFor(() => {
        expect(screen.getByText(advisory.title)).toBeInTheDocument();
      });

      await vi.advanceTimersByTimeAsync(2000);

      await vi.waitFor(() => {
        expect(screen.queryByText(advisory.title)).not.toBeInTheDocument();
      });
      expect(screen.getByText(/No active advisories/)).toBeInTheDocument();
    } finally {
      console.error = originalError;
    }
  }, 10000);
});
