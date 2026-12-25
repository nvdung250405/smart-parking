import { useEffect, type RefObject } from "react";

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

function isElementFocusable(element: HTMLElement): boolean {
  if (element.hasAttribute("disabled") || element.hidden) {
    return false;
  }
  if (element instanceof HTMLInputElement && element.type === "hidden") {
    return false;
  }
  if (element.getAttribute("aria-hidden") === "true") {
    return false;
  }
  if (element.closest('[inert], [aria-hidden="true"], [hidden]')) {
    return false;
  }
  if (typeof window !== "undefined") {
    const style = window.getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") {
      return false;
    }
  }
  return true;
}

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const candidates = container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR);
  const result: HTMLElement[] = [];
  for (const el of candidates) {
    if (isElementFocusable(el)) {
      result.push(el);
    }
  }
  return result;
}

export function useModalFocusTrap(
  active: boolean,
  containerRef: RefObject<HTMLElement | null>,
  initialFocusRef?: RefObject<HTMLElement | null>,
): void {
  useEffect(() => {
    if (!active) {
      return;
    }

    const container = containerRef.current;
    if (!container) {
      return;
    }

    const previousFocus =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;

    const initialTarget = initialFocusRef?.current ?? null;
    if (
      initialTarget &&
      container.contains(initialTarget) &&
      isElementFocusable(initialTarget)
    ) {
      initialTarget.focus();
    } else {
      const focusables = getFocusableElements(container);
      const firstFocusable = focusables[0];
      if (firstFocusable) {
        firstFocusable.focus();
      } else if (container.hasAttribute("tabindex")) {
        container.focus();
      }
    }

    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key !== "Tab") {
        return;
      }

      const currentContainer = containerRef.current;
      if (!currentContainer) {
        return;
      }

      const focusables = getFocusableElements(currentContainer);
      const firstFocusable = focusables[0];
      const lastFocusable = focusables[focusables.length - 1];

      if (!firstFocusable || !lastFocusable) {
        event.preventDefault();
        if (currentContainer.hasAttribute("tabindex")) {
          currentContainer.focus();
        }
        return;
      }

      const activeElement =
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;

      if (!activeElement || !currentContainer.contains(activeElement)) {
        event.preventDefault();
        if (event.shiftKey) {
          lastFocusable.focus();
        } else {
          firstFocusable.focus();
        }
        return;
      }

      if (event.shiftKey) {
        if (
          activeElement === firstFocusable ||
          activeElement === currentContainer
        ) {
          event.preventDefault();
          lastFocusable.focus();
        }
      } else if (activeElement === lastFocusable) {
        event.preventDefault();
        firstFocusable.focus();
      }
    };

    const handleFocusIn = (event: FocusEvent): void => {
      const currentContainer = containerRef.current;
      if (!currentContainer) {
        return;
      }
      const target = event.target;
      if (target instanceof Node && currentContainer.contains(target)) {
        return;
      }
      if (currentContainer.hasAttribute("tabindex")) {
        currentContainer.focus();
        return;
      }
      const focusables = getFocusableElements(currentContainer);
      focusables[0]?.focus();
    };

    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("focusin", handleFocusIn);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("focusin", handleFocusIn);
      if (previousFocus && previousFocus.isConnected) {
        previousFocus.focus();
      }
    };
  }, [active, containerRef, initialFocusRef]);
}
