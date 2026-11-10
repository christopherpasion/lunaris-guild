import React, { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

interface PortalModalProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  icon?: React.ReactNode;
  maxWidth?: "sm" | "md" | "lg" | "xl" | "2xl";
  children: React.ReactNode;
  closeOnEscape?: boolean;
  closeOnBackdropClick?: boolean;
}

const maxWidthClasses = {
  sm: "max-w-sm",
  md: "max-w-md",
  lg: "max-w-lg",
  xl: "max-w-xl",
  "2xl": "max-w-2xl"
};

/**
 * Standardized LUNARIS Guild Portal Modal.
 * - Backdrop click smoothly closes the modal.
 * - Escape key smoothly closes the modal.
 * - Modal content stops propagation to protect in-flight typing.
 * - Full WAI-ARIA dialog semantics (role="dialog", aria-modal="true", aria-labelledby).
 * - Focus trapping and focus restoration on dismiss.
 */
export const PortalModal: React.FC<PortalModalProps> = ({
  isOpen,
  onClose,
  title,
  subtitle,
  icon,
  maxWidth = "lg",
  children,
  closeOnEscape = true,
  closeOnBackdropClick = true
}) => {
  const modalRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const mouseDownTargetRef = useRef<EventTarget | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const closeOnEscapeRef = useRef(closeOnEscape);
  closeOnEscapeRef.current = closeOnEscape;
  const generatedId = React.useId();
  const titleId = `portal-modal-title-${generatedId.replace(/[^a-zA-Z0-9_-]/g, "")}`;

  // Prevent body scroll, manage focus trap and listen for Escape key while modal is active
  useEffect(() => {
    if (isOpen) {
      triggerRef.current = typeof document !== "undefined" ? (document.activeElement as HTMLElement | null) : null;
      const originalStyle = typeof window !== "undefined" ? window.getComputedStyle(document.body).overflow : "";
      if (typeof document !== "undefined") {
        document.body.style.overflow = "hidden";
      }

      // Focus first content focusable element inside modal (avoiding the close button), or fall back to container
      const focusTimer = setTimeout(() => {
        if (!modalRef.current) return;
        const focusable = Array.from(
          modalRef.current.querySelectorAll<HTMLElement>(
            'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
          )
        ).filter((el) => {
          if (el.hasAttribute("disabled") || el.tabIndex === -1) return false;
          // Do not initially focus the header Close button on dialog open
          if (el.getAttribute("aria-label") === "Close dialog") return false;
          return true;
        });

        if (focusable.length > 0) {
          focusable[0].focus();
        } else {
          modalRef.current.focus();
        }
      }, 50);

      const handleKeyDown = (e: KeyboardEvent) => {
        if (e.key === "Escape") {
          if (closeOnEscapeRef.current) {
            onCloseRef.current();
          }
          return;
        }

        if (e.key === "Tab" && modalRef.current) {
          const focusable = Array.from(
            modalRef.current.querySelectorAll<HTMLElement>(
              'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
            )
          ).filter((el) => !el.hasAttribute("disabled") && el.tabIndex !== -1);

          if (focusable.length === 0) {
            e.preventDefault();
            modalRef.current.focus();
            return;
          }

          const first = focusable[0];
          const last = focusable[focusable.length - 1];

          if (e.shiftKey) {
            if (document.activeElement === first) {
              e.preventDefault();
              last.focus();
            }
          } else {
            if (document.activeElement === last) {
              e.preventDefault();
              first.focus();
            }
          }
        }
      };

      if (typeof window !== "undefined") {
        window.addEventListener("keydown", handleKeyDown);
      }

      return () => {
        clearTimeout(focusTimer);
        if (typeof document !== "undefined") {
          document.body.style.overflow = originalStyle;
        }
        if (typeof window !== "undefined") {
          window.removeEventListener("keydown", handleKeyDown);
        }
        if (triggerRef.current && typeof triggerRef.current.focus === "function") {
          try {
            if (typeof document !== "undefined" && document.body && document.body.contains(triggerRef.current)) {
              triggerRef.current.focus();
            }
          } catch {
            // Gracefully handle unmounted or detached trigger element
          }
        }
      };
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const modalOverlay = (
    <div
      style={{ margin: 0 }}
      className={`fixed inset-0 z-[100] m-0 flex items-center justify-center bg-black/85 p-2 sm:p-4 overflow-y-auto ${closeOnBackdropClick ? "cursor-pointer" : "cursor-default"}`}
      onMouseDown={(e) => {
        mouseDownTargetRef.current = e.target;
      }}
      onClick={(e) => {
        if (
          closeOnBackdropClick &&
          e.target === e.currentTarget &&
          mouseDownTargetRef.current === e.currentTarget
        ) {
          onClose();
        }
      }}
    >
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={`w-full ${maxWidthClasses[maxWidth]} max-h-[calc(100dvh-1rem)] sm:max-h-[90vh] flex flex-col border border-slate-700/90 bg-[#090e1c] shadow-2xl rounded-lg overflow-hidden my-auto cursor-default outline-none`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 bg-[#060a14] px-4 py-3 sm:px-5 sm:py-4 shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            {icon && <div className="text-amber-400 shrink-0">{icon}</div>}
            <div className="min-w-0">
              <h3 id={titleId} className="text-sm sm:text-base font-bold text-white uppercase tracking-wider font-heading break-words leading-snug">
                {title}
              </h3>
              {subtitle && (
                <p className="text-[11px] sm:text-xs text-slate-400 font-sans mt-0.5 break-words leading-snug">
                  {subtitle}
                </p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="text-slate-400 hover:text-white transition-colors p-1.5 rounded hover:bg-slate-800/60 shrink-0 ml-2"
            title="Close dialog (X / Esc)"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-4 sm:p-6 text-slate-200 overflow-y-auto flex-1">
          {children}
        </div>
      </div>
    </div>
  );

  if (typeof document !== "undefined" && document.body) {
    return createPortal(modalOverlay, document.body);
  }

  return modalOverlay;
};
