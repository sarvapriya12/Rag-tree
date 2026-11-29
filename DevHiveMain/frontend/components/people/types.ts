/** One row of `GET /projects/{id}/audit` (docs/redesign/03-architecture-and-plan.md, A.8). */
export type AuditRow = {
  id: string; action: string; target: string; allowed: boolean;
  actor_id: string | null; actor_name: string | null; detail: string; created_at: string;
};
