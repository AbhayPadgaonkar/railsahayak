import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import StationYardLayout from "./stationyardlayout";
import { makeSchema, sensorSnapshot } from "@/test/helpers";

const getYardSchema = vi.fn();

vi.mock("@/lib/api", () => ({
  getYardSchema: (...args: unknown[]) => getYardSchema(...args),
}));

describe("StationYardLayout", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders legend rows and an SVG with signals and labels", () => {
    const { container } = render(
      <StationYardLayout schema={makeSchema()} />
    );
    expect(screen.getByText("Track Free")).toBeInTheDocument();
    expect(screen.getByText("Track Occupied")).toBeInTheDocument();
    expect(screen.getByText("Decision GO")).toBeInTheDocument();
    expect(screen.getByText("Decision HOLD")).toBeInTheDocument();

    const svg = container.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg!.getAttribute("viewBox")).toBe("0 0 600 200");
    expect(screen.getByText("UP MAIN")).toBeInTheDocument();
    expect(screen.getByText("Home UP")).toBeInTheDocument();
    expect(screen.getByText("Home DN")).toBeInTheDocument();
  });

  it("applies signal overrides and marks blocks from sensor zones occupied", () => {
    const { container } = render(
      <StationYardLayout
        schema={makeSchema()}
        sensorState={sensorSnapshot()}
      />
    );
    const svg = container.querySelector("svg")!;

    // Home UP overridden to red, Home DN to yellow
    const signalGroups = container.querySelectorAll("g");
    expect(signalGroups.length).toBeGreaterThan(0);

    // Paths representing the occupied zone slice should be red (#ef4444)
    const paths = Array.from(svg.querySelectorAll("path"));
    expect(paths.length).toBeGreaterThan(0);
    const redPaths = paths.filter(
      (p) => p.getAttribute("stroke") === "#ef4444"
    );
    expect(redPaths.length).toBeGreaterThan(0);
  });

  it("colors the leftmost track slices independently when a block has split sections", () => {
    const schema = makeSchema({
      signals: [
        { id: "OW_UP", name: "Outer UP", line: "UP_MAIN", at_x: 100, initial_state: "green" },
        { id: "HOME_UP", name: "Home UP", line: "UP_MAIN", at_x: 300, initial_state: "green" },
      ],
      sections: [
        { id: "TC_AB_APPROACH_UP", line: "UP_MAIN", from_x: 0, to_x: 100, block: "ST_A1_AB" },
        { id: "TC_AB_ENTRY_UP", line: "UP_MAIN", from_x: 100, to_x: 300, block: "ST_A1_AB" },
        { id: "TC_BC_UP", line: "UP_MAIN", from_x: 300, to_x: 600, block: "ST_A1_BC" },
        { id: "TC_AB_DN", line: "DN_MAIN", from_x: 0, to_x: 300, block: "ST_A1_AB" },
        { id: "TC_BC_DN", line: "DN_MAIN", from_x: 300, to_x: 600, block: "ST_A1_BC" },
      ],
    });
    const baseZones = {
      TC_AB_APPROACH_UP: true,
      TC_AB_ENTRY_UP: false,
      TC_BC_UP: false,
      TC_AB_DN: false,
      TC_BC_DN: false,
    };
    const { container, rerender } = render(
      <StationYardLayout
        schema={schema}
        sensorState={sensorSnapshot({ zones: baseZones, signals: {}, trains: [] })}
      />
    );
    const stroke = (id: string) =>
      container.querySelector(`#${id}`)?.getAttribute("stroke");

    expect(stroke("UP_MAIN__0")).toBe("#ef4444");
    expect(stroke("UP_MAIN__1")).toBe("#22c55e");

    rerender(
      <StationYardLayout
        schema={schema}
        sensorState={sensorSnapshot({
          zones: { ...baseZones, TC_AB_APPROACH_UP: false, TC_AB_ENTRY_UP: true },
          signals: {},
          trains: [],
        })}
      />
    );
    expect(stroke("UP_MAIN__0")).toBe("#22c55e");
    expect(stroke("UP_MAIN__1")).toBe("#ef4444");
  });

  it("renders decision markers with train ids, speed labels and hold/go colors", () => {
    const { container } = render(
      <StationYardLayout
        schema={makeSchema()}
        sensorState={sensorSnapshot()}
      />
    );
    expect(container.textContent).toContain("UP-101");
    expect(container.textContent).toContain("100");
    expect(container.textContent).toContain("DN-202");

    const goCircles = container.querySelectorAll("circle[fill='#10b981']");
    const holdCircles = container.querySelectorAll("circle[fill='#ef4444']");
    // one GO marker + base animated train circles don't use these fills
    expect(goCircles.length).toBeGreaterThanOrEqual(1);
    expect(holdCircles.length).toBeGreaterThanOrEqual(1);
  });

  it("positions train markers inside their block according to line direction", () => {
    const { container } = render(
      <StationYardLayout
        schema={makeSchema()}
        sensorState={sensorSnapshot({
          trains: [
            {
              train_id: "UP-T",
              block_id: "ST_A1_AB",
              line_id: "UP_MAIN",
              position: 0.25,
              allow_movement: true,
              max_speed: 80,
              signal_state: "GREEN",
            },
            {
              train_id: "DN-T",
              block_id: "ST_A1_BC",
              line_id: "DN_MAIN",
              position: 0.25,
              allow_movement: false,
              max_speed: null,
              signal_state: "RED",
            },
          ],
        })}
      />
    );

    const markerGroup = (label: string) =>
      Array.from(container.querySelectorAll("text"))
        .find((el) => el.textContent?.startsWith(label))
        ?.closest("g");

    expect(markerGroup("UP-T")?.getAttribute("transform")).toBe("translate(75, 50)");
    expect(markerGroup("DN-T")?.getAttribute("transform")).toBe("translate(525, 100)");
  });

  it("positions DN_LOOP train markers in the DN direction", () => {
    const base = makeSchema();
    const { container } = render(
      <StationYardLayout
        schema={makeSchema({
          lines: [
            ...base.lines,
            { id: "DN_LOOP", y: 150, direction: "COMMON", from_x: 400, to_x: 600 },
          ],
          blocks: base.blocks.map((b) =>
            b.id === "ST_A1_BC"
              ? {
                  ...b,
                  lines: [
                    ...b.lines,
                    { line: "DN_LOOP", from_x: 400, to_x: 600 },
                  ],
                }
              : b
          ),
          sections: [
            ...(base.sections ?? []),
            {
              id: "TC_ST_A1_DN_LOOP",
              line: "DN_LOOP",
              from_x: 400,
              to_x: 600,
              block: "ST_A1_BC",
            },
          ],
        })}
        sensorState={sensorSnapshot({
          trains: [
            {
              train_id: "LOOP-DN",
              block_id: "ST_A1_BC",
              line_id: "DN_LOOP",
              position: 0.25,
              allow_movement: true,
              max_speed: 60,
              signal_state: "GREEN",
            },
          ],
        })}
      />
    );

    const markerGroup = Array.from(container.querySelectorAll("text"))
      .find((el) => el.textContent?.startsWith("LOOP-DN"))
      ?.closest("g");
    // DN loop travel runs from x=600 down to x=400.
    expect(markerGroup?.getAttribute("transform")).toBe("translate(550, 150)");
  });

  it("shows a station stop badge with dwell countdown for halted trains", () => {
    const { container } = render(
      <StationYardLayout
        schema={makeSchema()}
        sensorState={sensorSnapshot({
          trains: [
            {
              train_id: "STOP-1",
              block_id: "ST_A1_BC",
              line_id: "UP_MAIN",
              position: 1,
              allow_movement: true,
              max_speed: 90,
              signal_state: "GREEN",
              stopped: true,
              dwell_remaining_sec: 30,
            },
          ],
        })}
      />
    );

    expect(screen.getByText("Station Stop")).toBeInTheDocument();
    expect(container.textContent).toContain("STOP-1");
    expect(container.textContent).toContain("STOP 30s");
    expect(
      container.querySelectorAll("circle[fill='#f59e0b']").length
    ).toBeGreaterThanOrEqual(1);
  });

  it("shows station stop, loop hold and outer wait badges together", () => {
    const { container } = render(
      <StationYardLayout
        schema={makeSchema()}
        sensorState={sensorSnapshot({
          trains: [
            {
              train_id: "MAIN-STOP",
              block_id: "ST_A1_BC",
              line_id: "UP_MAIN",
              position: 1,
              allow_movement: true,
              max_speed: 80,
              signal_state: "GREEN",
              stopped: true,
              dwell_remaining_sec: 30,
              in_loop: false,
              loop_waiting: false,
              waiting_at_outer: false,
            },
            {
              train_id: "LOOP-HOLD",
              block_id: "ST_A1_BC",
              line_id: "UP_LOOP",
              position: 0.4,
              allow_movement: true,
              max_speed: 30,
              signal_state: "GREEN",
              stopped: false,
              dwell_remaining_sec: 0,
              in_loop: true,
              loop_waiting: true,
              waiting_at_outer: false,
            },
            {
              train_id: "OUTER-WAIT",
              block_id: "ST_A1_AB",
              line_id: "UP_MAIN",
              position: 0.38,
              allow_movement: false,
              max_speed: 0,
              signal_state: "RED",
              stopped: false,
              dwell_remaining_sec: 0,
              in_loop: false,
              loop_waiting: false,
              waiting_at_outer: true,
            },
          ],
        })}
      />
    );

    expect(screen.getByText("Loop Route")).toBeInTheDocument();
    expect(screen.getByText("Outer Wait")).toBeInTheDocument();
    expect(container.textContent).toContain("MAIN-STOP");
    expect(container.textContent).toContain("LOOP-HOLD");
    expect(container.textContent).toContain("OUTER-WAIT");
    expect(container.textContent).toContain("STOP 30s");
    expect(container.textContent).toContain("LOOP HOLD");
    expect(container.textContent).toContain("OUTER WAIT");
    expect(
      container.querySelectorAll("circle[fill='#f59e0b']").length
    ).toBeGreaterThanOrEqual(1);
    expect(
      container.querySelectorAll("circle[fill='#38bdf8']").length
    ).toBeGreaterThanOrEqual(1);
    expect(
      container.querySelectorAll("circle[fill='#f97316']").length
    ).toBeGreaterThanOrEqual(1);
  });

  it("renders live signal aspects from the sensor snapshot", () => {
    const schema = makeSchema({
      signals: [
        { id: "S_RED", name: "Red", line: "UP_MAIN", at_x: 100, initial_state: "green" },
        { id: "S_SY", name: "Single Yellow", line: "UP_MAIN", at_x: 200, initial_state: "green" },
        { id: "S_DY", name: "Double Yellow", line: "UP_MAIN", at_x: 300, initial_state: "green" },
        { id: "S_GREEN", name: "Green", line: "UP_MAIN", at_x: 400, initial_state: "red" },
      ],
    });
    const snapshot = sensorSnapshot({
      signals: {
        S_RED: "red",
        S_SY: "single_yellow",
        S_DY: "double_yellow",
        S_GREEN: "green",
      },
      trains: [],
    });

    const { container, rerender } = render(
      <StationYardLayout schema={schema} sensorState={snapshot} />
    );
    const lit = (fill: string) =>
      Array.from(container.querySelectorAll("svg circle")).filter(
        (c) => c.getAttribute("fill") === fill
      ).length;

    expect(lit("red")).toBe(1);
    // single yellow lamp lit for single_yellow and double_yellow signs,
    // plus the second yellow lamp on the double_yellow sign.
    expect(lit("#facc15")).toBe(3);
    expect(lit("limegreen")).toBe(1);

    rerender(
      <StationYardLayout
        schema={schema}
        sensorState={sensorSnapshot({
          signals: {
            S_RED: "green",
            S_SY: "green",
            S_DY: "green",
            S_GREEN: "green",
          },
          trains: [],
        })}
      />
    );
    expect(lit("red")).toBe(0);
    expect(lit("#facc15")).toBe(0);
    expect(lit("limegreen")).toBe(4);
  });

  it("falls back to the bundled demo layout when the schema fetch fails", async () => {
    getYardSchema.mockRejectedValue(new Error("unreachable"));
    render(<StationYardLayout stationId="st_unknown" />);
    await waitFor(() => {
      expect(screen.getByText("UP LOOP")).toBeInTheDocument();
    });
    expect(getYardSchema).toHaveBeenCalledWith("st_unknown");
  });

  it("fetches the schema when none is provided", async () => {
    getYardSchema.mockResolvedValue(makeSchema());
    render(<StationYardLayout stationId="st_a1" />);
    await waitFor(() => {
      expect(getYardSchema).toHaveBeenCalledWith("st_a1");
    });
    await waitFor(() => {
      expect(screen.getByText("Home UP")).toBeInTheDocument();
    });
  });
});