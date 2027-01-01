import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { NodeDetails } from "../../components/NodeDetails";
import type { GraphNode } from "../../types/graph";

const { getClassDetails, getEndpointDetails } = vi.hoisted(() => ({
  getClassDetails: vi.fn(),
  getEndpointDetails: vi.fn(),
}));
vi.mock("../../hooks/usePyloid", () => ({
  usePyloid: () => ({ getClassDetails, getEndpointDetails }),
}));

const pier: GraphNode = { type: "class", id: "1", label: "Pier", metadata: { fqn: "port.Pier" } };
const boat: GraphNode = { type: "class", id: "2", label: "Boat", metadata: { fqn: "port.Boat" } };
const endpoint: GraphNode = { type: "endpoint", id: "3", label: "GET /pier", metadata: { method: "GET", path: "/pier" } };
const endpointData = {
  httpMethod: "GET", path: "/pier", handlerClass: "port.Pier",
  handlerMethod: "getPier", parameters: [], requestBody: null, responseType: "String",
};
const props = {
  isCollapsed: false, onToggleCollapse: vi.fn(), onClose: vi.fn(), onOpenFile: vi.fn(),
  onNavigateToNode: vi.fn(), allNodes: [pier, boat, endpoint],
};
const details = (superclass: string) => ({ superclass, interfaces: [], methods: [], fields: [] });

beforeEach(() => {
  vi.clearAllMocks();
  getEndpointDetails.mockResolvedValue(endpointData);
});

it("never paints an old class response over the current selection", async () => {
  let release!: (data: unknown) => void;
  getClassDetails.mockReturnValueOnce(new Promise(resolve => { release = resolve; }))
    .mockResolvedValueOnce(details("Vessel"));
  const { rerender } = render(<NodeDetails {...props} node={pier} />);
  expect(getClassDetails).toHaveBeenCalledWith("port.Pier");
  rerender(<NodeDetails {...props} node={boat} />);
  await screen.findByText("Vessel");
  await act(async () => release(details("Structure")));
  expect(screen.getByText("Vessel")).toBeVisible();
  expect(screen.queryByText("Structure")).toBeNull();
});

it("leaves scalar response types as text without a missing-class IPC call", async () => {
  getClassDetails.mockResolvedValue({ error: "Unknown class" });
  render(<NodeDetails {...props} node={endpoint} />);
  await screen.findByText("String");
  expect(getClassDetails).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "port.Pier" }));
  expect(props.onNavigateToNode).toHaveBeenCalledWith(pier.id);
});

it("resolves a shared request and response class once by full name", async () => {
  getEndpointDetails.mockResolvedValue({ ...endpointData, requestBody: "Boat", responseType: "port.Boat" });
  getClassDetails.mockResolvedValue({
    ...details("Vessel"), fields: [{ type: "String", name: "sail", modifiers: [] }],
  });
  render(<NodeDetails {...props} node={endpoint} />);
  expect(await screen.findAllByText(/"sail": "string"/)).toHaveLength(2);
  expect(getClassDetails).toHaveBeenCalledTimes(1);
  expect(getClassDetails).toHaveBeenCalledWith("port.Boat");
});
