import { lazy, Suspense, type ComponentPropsWithRef } from "react";
export type { GraphViewHandle } from "./GraphView";

const Canvas = lazy(() => import("./GraphView").then(({ GraphView }) => ({ default: GraphView })));

// Both the workspace and onboarding preview share this boundary and imperative ref.
export function GraphView(props: ComponentPropsWithRef<typeof Canvas>) {
  return (
    <Suspense fallback={<div role="status" className="flex-1 p-4">Loading graph…</div>}>
      <Canvas {...props} />
    </Suspense>
  );
}
