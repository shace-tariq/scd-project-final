import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ApprovalPrompt from "../components/ApprovalPrompt.jsx";
import CompareTable from "../components/CompareTable.jsx";
import EventLog from "../components/EventLog.jsx";
import Questions from "../components/Questions.jsx";
import VerdictCard from "../components/VerdictCard.jsx";
import { borderline, goVerdict, insufficient } from "./fixtures.js";

describe("VerdictCard", () => {
  it("shows label, score, confidence, gates and evidence links", () => {
    render(<VerdictCard verdict={goVerdict} evidence={[{ evidence_id: "card_0#c0", url: "https://news.ycombinator.com/item?id=1" }]} />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("GO");
    expect(screen.getByText("score 76.4 / 100")).toBeInTheDocument();
    expect(screen.getByText("confidence 82%")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "card_0#c0" })).toHaveAttribute("href", "https://news.ycombinator.com/item?id=1");
    expect(screen.getByText("Demand / pain").closest("tr")).toHaveClass("weakest");
    expect(screen.getByTestId("sensitivity")).toHaveTextContent("0 of 14");
  });

  it("marks borderline verdicts and lists what would make it GO", () => {
    render(<VerdictCard verdict={borderline} />);
    expect(screen.getByText("BORDERLINE")).toBeInTheDocument();
    expect(screen.getByText(/raise demand_pain from 2.0 to 3.5/)).toBeInTheDocument();
    expect(screen.getByTestId("sensitivity")).toHaveTextContent("2 of 14");
  });

  it("renders an INSUFFICIENT EVIDENCE card without a score table", () => {
    render(<VerdictCard verdict={insufficient} />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("INSUFFICIENT EVIDENCE");
    expect(screen.getByText("a second platform")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("links evidence given as a map from the orchestrator", () => {
    render(<VerdictCard verdict={goVerdict} evidence={{ "card_1#c0": { url: "https://github.com/x/y", quote: "q" } }} />);
    expect(screen.getByRole("link", { name: "card_1#c0" })).toHaveAttribute("href", "https://github.com/x/y");
  });

  it("shows a cached pill on cache hits", () => {
    render(<VerdictCard verdict={goVerdict} cacheHit />);
    expect(screen.getByText("cached")).toBeInTheDocument();
  });
});

describe("EventLog", () => {
  it("shows the spend and logs each event to the console, not the page", () => {
    const debug = vi.spyOn(console, "debug").mockImplementation(() => {});
    const events = [
      { seq: 1, type: "state", agent: "orchestrator", message: "INTAKE -> EVIDENCE", spend_usd: 0 },
      { seq: 2, type: "fallback", agent: "scorer", message: "hosted model timed out, using rules", spend_usd: 0.0021 },
    ];
    render(<EventLog events={events} />);
    expect(screen.getByTestId("event-log")).toHaveTextContent("Spent so far: $0.0021");
    expect(screen.queryByText("hosted model timed out, using rules")).not.toBeInTheDocument();
    expect(debug).toHaveBeenCalledTimes(2);
    debug.mockRestore();
  });
  it("shows a waiting message with no events", () => {
    render(<EventLog events={[]} />);
    expect(screen.getByText(/Waiting for the agents/)).toBeInTheDocument();
  });
});

describe("ApprovalPrompt", () => {
  it("shows the cost and calls back with the decision", () => {
    const onDecide = vi.fn();
    render(<ApprovalPrompt approval={{ action: "deep_search", estimated_cost_usd: 0.04, spent_usd: 0.002, budget_usd: 0.03 }} onDecide={onDecide} />);
    expect(screen.getByRole("dialog")).toHaveTextContent("$0.040");
    fireEvent.click(screen.getByText("Decline"));
    fireEvent.click(screen.getByText("Approve"));
    expect(onDecide.mock.calls).toEqual([[false], [true]]);
  });
  it("renders nothing without a request", () => {
    const { container } = render(<ApprovalPrompt approval={null} onDecide={() => {}} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("Questions", () => {
  it("collects answers per question", () => {
    const onSubmit = vi.fn();
    render(<Questions questions={["Who is the customer?"]} onSubmit={onSubmit} />);
    fireEvent.change(screen.getByLabelText("Who is the customer?"), { target: { value: "first-year students" } });
    fireEvent.click(screen.getByText("Continue"));
    expect(onSubmit).toHaveBeenCalledWith({ "Who is the customer?": "first-year students" });
  });
});

describe("CompareTable", () => {
  it("shows deltas and whether the verdict changed", () => {
    const data = {
      a: { version: 1, verdict: "GO", score: 76.4 },
      b: { version: 2, verdict: "PIVOT", score: 61.0, change: "what-if: demand_pain -> 1.0" },
      dimensions: [{ dimension: "demand_pain", a: 4, b: 1, delta: -3 }, { dimension: "risk", a: 4, b: 4, delta: 0 }],
      verdict_changed: true,
    };
    render(<CompareTable data={data} />);
    expect(screen.getByTestId("compare")).toHaveTextContent("verdict changed");
    expect(screen.getByText("-3.0")).toHaveClass("down");
  });
});
