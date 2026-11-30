import type { Metadata } from "next";
import { Suspense } from "react";

import { ExperimentView } from "@/components/evaluation";

export const metadata: Metadata = { title: "Experiment" };

export default function Page({ params }: PageProps<"/evaluation/experiments/[id]">) {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
      <ExperimentView params={params} />
    </Suspense>
  );
}
