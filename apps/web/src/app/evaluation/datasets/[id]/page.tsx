import type { Metadata } from "next";
import { Suspense } from "react";

import { DatasetView } from "@/components/evaluation";

export const metadata: Metadata = { title: "Evaluation dataset" };

export default function Page({ params }: PageProps<"/evaluation/datasets/[id]">) {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading…</p>}>
      <DatasetView params={params} />
    </Suspense>
  );
}
