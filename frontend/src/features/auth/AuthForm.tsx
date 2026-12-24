"use client";

import { useId, type InputHTMLAttributes, type ReactNode } from "react";
import { cx } from "@/components/ui/cx";

/**
 * Login / signup / password-reset card (Figma 52:2116 · 52:2387 · 134:4077): 440px card with
 * a 28px title and a one-line description, centred under the header; full width on mobile.
 */
export function AuthCard({
  title,
  description,
  step,
  children,
}: {
  title: string;
  description?: ReactNode;
  /** "1 / 4 단계" line of the password-reset flow. */
  step?: string;
  children: ReactNode;
}) {
  return (
    <div className="kt-container kt-page-y flex justify-center">
      <section
        aria-labelledby="auth-title"
        className="flex w-full max-w-[440px] flex-col gap-4 rounded-card border border-line bg-surface kt-card-pad"
      >
        <h1 id="auth-title" className="text-heading font-bold text-fg">
          {title}
        </h1>
        {step && <p className="text-small text-fg-secondary">{step}</p>}
        {description && <p className="text-body text-fg-secondary">{description}</p>}
        {children}
      </section>
    </div>
  );
}

const INPUT =
  "min-h-11 w-full rounded-control border bg-surface px-3 text-body text-fg placeholder:text-fg-muted " +
  "disabled:bg-subtle disabled:text-fg-secondary read-only:bg-subtle";

/** Labelled input with an optional rule hint above it and an error under it. */
export function Field({
  label,
  hint,
  error,
  className,
  ...input
}: {
  label: string;
  hint?: ReactNode;
  error?: string | null;
} & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className={cx("flex flex-col gap-1.5", className)}>
      <label htmlFor={id} className="text-label font-bold text-fg">
        {label}
      </label>
      {hint && (
        <p id={`${id}-hint`} className="text-small text-fg-secondary">
          {hint}
        </p>
      )}
      <input
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={cx(hint ? `${id}-hint` : null, error ? `${id}-error` : null) || undefined}
        className={cx(INPUT, error ? "border-error" : "border-line-strong")}
        {...input}
      />
      {error && (
        <p id={`${id}-error`} role="alert" className="text-small font-medium text-error">
          {error}
        </p>
      )}
    </div>
  );
}

/** Form-level message: failure (alert) or plain notice (status). */
export function FormMessage({ tone, children }: { tone: "error" | "info" | "success"; children: ReactNode }) {
  return (
    <p
      role={tone === "error" ? "alert" : "status"}
      className={cx(
        "rounded-control p-3 text-label",
        tone === "error" && "bg-error-bg text-error",
        tone === "info" && "bg-subtle text-fg-secondary",
        tone === "success" && "bg-live-bg font-medium text-live",
      )}
    >
      {children}
    </p>
  );
}
