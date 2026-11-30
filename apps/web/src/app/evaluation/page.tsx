import type { Metadata } from "next";

import { EvaluationStudio } from "@/components/evaluation";

export const metadata: Metadata = { title: "Evaluation Studio" };

export default function Page() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">Evaluation Studio</h1>
        <p className="mt-1 text-sm text-muted">Measure retrieval and answers on your own questions, compare configurations with significance tests, promote the winner after approval and guard against regressions.</p>
      </header>
      <EvaluationStudio />
    </div>
  );
}
