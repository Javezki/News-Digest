import { useEffect, useRef, useState, type ReactNode } from 'react';

// Keyboard/mouse-accessible hover popover. Opening and closing animate
// (scale + fade) unless the user prefers reduced motion; Escape closes and
// focus is handled by the trigger element.
export default function Popover({
  label,
  children,
}: {
  label: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  const closeTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false);
    }
    if (open) document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open]);

  useEffect(() => () => window.clearTimeout(closeTimer.current), []);

  function show() {
    window.clearTimeout(closeTimer.current);
    setOpen(true);
  }
  function hide() {
    // Small delay so the pointer can travel into the popover.
    window.clearTimeout(closeTimer.current);
    closeTimer.current = window.setTimeout(() => setOpen(false), 150);
  }

  return (
    <span
      className="popover-anchor"
      ref={ref}
      onMouseEnter={show}
      onMouseLeave={hide}
      onFocus={() => setOpen(true)}
      onBlur={(e) => {
        if (!ref.current?.contains(e.relatedTarget as Node)) setOpen(false);
      }}
    >
      {label}
      <span
        className={`popover-panel${open ? ' open' : ''}`}
        role="dialog"
        aria-hidden={!open}
        onMouseEnter={show}
        onMouseLeave={hide}
      >
        {children}
      </span>
    </span>
  );
}