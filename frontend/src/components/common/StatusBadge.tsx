import { Badge, type BadgeProps } from "@/components/ui/badge";

const STATUS_VARIANTS: Record<string, BadgeProps["variant"]> = {
  complete: "success",
  "ready for generation": "success",
  cad_ready: "success",
  approved: "success",
  completed: "success",
  passed: "success",
  parsed: "success",
  verified: "success",
  active: "success",
  full: "success",

  "needs review": "warning",
  needs_review: "warning",
  waiting_for_review: "warning",
  pending_review: "warning",
  pending: "warning",
  partial: "warning",
  partial_support: "warning",
  ocr_required: "warning",
  warning: "warning",
  unverified: "warning",
  incomplete: "warning",
  user_provided: "info",

  processing: "info",
  queued: "info",
  uploaded: "secondary",
  inferred: "warning",

  "conflicting data": "danger",
  conflicting_data: "danger",
  "generation blocked": "danger",
  generation_blocked: "danger",
  conflicting: "danger",
  conflict: "danger",
  failed: "danger",
  rejected: "danger",
  critical: "danger",
  unsupported: "danger",
  cancelled: "secondary",
};

export function StatusBadge({ status }: { status: string }) {
  const normalized = status.toLowerCase();
  const variant = STATUS_VARIANTS[normalized] ?? "secondary";
  const label = status.replace(/_/g, " ");
  return (
    <Badge variant={variant} className="capitalize">
      {label}
    </Badge>
  );
}
