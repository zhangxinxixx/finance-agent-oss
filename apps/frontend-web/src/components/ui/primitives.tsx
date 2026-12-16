import type { ButtonHTMLAttributes, ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";

type ButtonVariant = "default" | "primary" | "ghost";
type ButtonSize = "md" | "sm" | "icon";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

/** Shared button primitive aligned with v3.3.8 editorial tokens. */
export function Button({
  variant = "default",
  size = "md",
  className = "",
  type = "button",
  ...rest
}: ButtonProps) {
  const classes = [
    "v338-btn",
    variant === "primary" ? "v338-btn-primary" : variant === "ghost" ? "v338-btn-ghost" : "",
    size === "sm" ? "v338-btn-sm" : size === "icon" ? "v338-btn-icon" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");
  return <button type={type} className={classes} {...rest} />;
}

export type GoldImpactTone = "support" | "pressure" | "mixed" | "unknown";

const IMPACT_LABELS: Record<GoldImpactTone, string> = {
  support: "偏多支撑",
  pressure: "偏空承压",
  mixed: "分歧/待验证",
  unknown: "未知/历史",
};

/** Unified 4-state gold impact badge (green/red/amber/gray). */
export function ImpactBadge({
  tone,
  label,
  className = "",
}: {
  tone: GoldImpactTone;
  label?: string;
  className?: string;
}) {
  return (
    <span className={`v338-impact-badge is-${tone} ${className}`.trim()}>
      {label ?? IMPACT_LABELS[tone]}
    </span>
  );
}

export type PillTone = "neutral" | "good" | "bad" | "warn" | "info";

/** Compact status pill for data freshness, route status, and quality gates. */
export function StatusPill({
  tone = "neutral",
  children,
  className = "",
}: {
  tone?: PillTone;
  children: ReactNode;
  className?: string;
}) {
  const toneClass = tone === "neutral" ? "" : `is-${tone}`;
  return <span className={`v338-pill ${toneClass} ${className}`.trim()}>{children}</span>;
}

/** Accessible modal dialog built on Radix UI Dialog primitives. */
export function ModalDialog({
  open,
  onOpenChange,
  title,
  description,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="v338-dialog-overlay" />
        <Dialog.Content className="v338-dialog-content">
          <div className="v338-dialog-head">
            <div>
              <Dialog.Title className="v338-dialog-title">{title}</Dialog.Title>
              {description ? (
                <Dialog.Description className="text-[12px] text-[var(--ink-muted)] mt-0.5">
                  {description}
                </Dialog.Description>
              ) : null}
            </div>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="关闭弹窗">
                <X size={15} />
              </Button>
            </Dialog.Close>
          </div>
          <div className="v338-dialog-body">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Unified loading / empty / error feedback surface with optional retry action. */
export function StateNotice({
  kind,
  title,
  message,
  onRetry,
}: {
  kind: "loading" | "empty" | "error";
  title: string;
  message?: string;
  onRetry?: () => void;
}) {
  return (
    <div className="v338-state-box" role={kind === "error" ? "alert" : "status"}>
      <strong>{title}</strong>
      {message ? <p className="text-[12px] text-[var(--ink-3)] max-w-[54ch]">{message}</p> : null}
      {onRetry ? (
        <Button size="sm" onClick={onRetry}>
          重新加载
        </Button>
      ) : null}
    </div>
  );
}
