export interface QualificationDecision {
  status: "allowed" | "blocked" | "unknown";
  source: string | null;
  reason: string;
}

export interface RunQualification {
  run_status: string;
  stage_gate: QualificationDecision;
  final_publication: QualificationDecision;
  simulation: QualificationDecision;
}
