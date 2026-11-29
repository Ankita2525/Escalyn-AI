/** Shown for as long as the deployment runs the mock model (from the API's own provider). */
export function SimulationNotice({ simulated }: { simulated: boolean }) {
  if (!simulated) return null;
  return (
    <p role="note"
      className="border-b border-amber-300 bg-amber-50 px-4 py-1.5 text-xs text-amber-950">
      <strong>Simulated answers:</strong> this demo uses a rule-based mock, not a real AI model.
    </p>
  );
}
