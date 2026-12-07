// Bias badge: the app's single visual anchor. A blue -> red diverging
// scale with a distinct grey center, used identically in popovers, the
// summary sources section, and the Sources page.

const SCALE: Record<string, { label: string; bg: string; fg: string }> = {
  'far-left': { label: 'Far left', bg: '#1d4f8c', fg: '#f2f6fb' },
  left: { label: 'Left', bg: '#4a7ab5', fg: '#ffffff' },
  'center-left': { label: 'Center-left', bg: '#8fa8c4', fg: '#10151c' },
  center: { label: 'Center', bg: '#e8e4da', fg: '#1d222b' },
  'center-right': { label: 'Center-right', bg: '#c49a8f', fg: '#1d1310' },
  right: { label: 'Right', bg: '#b5533c', fg: '#ffffff' },
  'far-right': { label: 'Far right', bg: '#8c2418', fg: '#fbeeea' },
  unknown: { label: 'Unknown', bg: '#dfe1e3', fg: '#3c4350' },
};

export function biasLabel(bias?: string): string {
  return SCALE[bias ?? '']?.label ?? 'Unknown';
}

export default function BiasBadge({
  bias,
  title,
}: {
  bias?: string;
  title?: string;
}) {
  const entry = SCALE[bias ?? ''] ?? SCALE['unknown'];
  return (
    <span
      className="bias-badge"
      style={{ background: entry.bg, color: entry.fg }}
      title={title ?? `Bias: ${entry.label}`}
    >
      {entry.label}
    </span>
  );
}