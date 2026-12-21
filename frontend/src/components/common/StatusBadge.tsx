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
  "ai extracted": "success",
  "combined extraction": "success",
  gemini_structured_extraction: "info",
  merged_extraction: "success",

  "needs review": "warning",
  needs_review: "warning",
  needs_clarification: "warning",
  "needs clarification": "warning",
  waiting_for_review: "warning",
  pending_review: "warning",
  pending: "warning",
  partial: "warning",
  partial_support: "warning",
  ocr_required: "warning",
  warning: "warning",
  unverified: "warning",
  incomplete: "warning",
  "ai unavailable": "warning",
  "retry pending": "warning",
  retry_pending: "warning",
  blocked_by_quota: "warning",
  gemini_vision_ocr: "warning",
  tesseract_ocr: "warning",
  user_provided: "info",
  "deterministic extracted": "info",
  deterministic_table_extraction: "info",
  ezdxf_entity_extraction: "info",
  deterministic_regex_extraction: "secondary",
  pdf_text_extraction: "secondary",

  processing: "info",
  queued: "info",
  uploaded: "secondary",
  inferred: "warning",

  "conflicting data": "danger",
  conflicting_data: "danger",
  "generation blocked": "danger",
  generation_blocked: "danger",
  "extraction failed": "danger",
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
