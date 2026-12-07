import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import BiasBadge, { biasLabel } from '../BiasBadge';
import type { Claim, ClaimSource, Summary } from '../types';

function confidenceLabel(c?: number): string {
  if (c === undefined || c === null) return 'Confidence not recorded';
  const pct = Math.round(c * 100);
  if (pct >= 75) return `High confidence (${pct}%)`;
  if (pct >= 45) return `Moderate confidence (${pct}%)`;
  return `Low confidence (${pct}%)`;
}

// Renders claim text, splitting `[n]` citation markers into sup markers that
// reference the claim with that 1-based number. Out-of-range markers render
// as plain text.
function renderClaimText(
  text: string,
  getClaim: (n: number) => Claim | undefined,
): ReactNode[] {
  const parts = text.split(/\[(\d+)\]/);
  return parts.map((part, i) => {
    if (i % 2 === 1) {
      const n = Number(part);
      const target = getClaim(n);
      if (!target) return <span key={i}>{`[${part}]`}</span>;
      return (
        <CitationMarker
          key={i}
          number={n}
          label={`Claim ${n} — show confidence analysis`}
        >
          <p className="blurb">{shortSummary(target.claim)}</p>
          <h3>Confidence</h3>
          <p>{confidenceLabel(target.confidence)}</p>
          <span className="teaser-hint">Click for full analysis</span>
        </CitationMarker>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

function SourceDetails({ src }: { src: ClaimSource }) {
  return (
    <>
      <span className="src-title">
        {src.url ? (
          <a href={src.url} rel="noreferrer" target="_blank">
            {src.title || src.domain}
          </a>
        ) : (
          src.title || src.domain
        )}
      </span>
      <span className="src-line">
        <a href={`https://${src.domain}`} rel="noreferrer" target="_blank">
          {src.domain}
        </a>
        <BiasBadge
          bias={src.bias?.bias}
          title={`Bias: ${src.bias?.bias ?? 'unknown'}`}
        />
      </span>
      <h3>Author</h3>
      {src.author ? (
        <p>
          By {src.author}
          {src.author_notes ? <> — {src.author_notes}</> : null}
        </p>
      ) : (
        <p className="notes">Author not recorded.</p>
      )}
      <h3>Why this rating</h3>
      {src.bias?.notes ? (
        <p>{src.bias.notes}</p>
      ) : (
        <p className="notes">No bias notes were recorded for this source.</p>
      )}
    </>
  );
}

// Shortened claim for one-line summaries: ~180 chars max.
function shortSummary(text: string): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (clean.length <= 180) return clean;
  return `${clean.slice(0, 177)}…`;
}

// Superscript numeric marker `[n]` that shows a short teaser on hover and
// opens the full detail modal on click.
function CitationMarker({
  number,
  label,
  children,
}: {
  number: number;
  label: string;
  children: ReactNode;
}) {
  const [showTip, setShowTip] = useState(false);
  const [tipPos, setTipPos] = useState<{ top: number; left: number } | null>(
    null,
  );
  const hideTimer = useRef<number | undefined>(undefined);

  const readPos = useCallback((rect: DOMRect) => {
    const width = 320;
    let left = rect.left + rect.width / 2 - width / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
    // Prefer below the marker; flip above when there's no room.
    const top =
      rect.bottom + 72 > window.innerHeight
        ? Math.max(8, rect.top - 84)
        : rect.bottom + 8;
    setTipPos({ top, left });
  }, []);

  return (
    <span
      className="claim-cite"
      onMouseEnter={(e) => {
        window.clearTimeout(hideTimer.current);
        const rect = e.currentTarget.getBoundingClientRect();
        readPos(rect);
        setShowTip(true);
      }}
      onMouseLeave={() => {
        window.clearTimeout(hideTimer.current);
        // Small grace period so the pointer can reach the teaser.
        hideTimer.current = window.setTimeout(() => setShowTip(false), 120);
      }}
    >
      <button
        type="button"
        className="citation"
        aria-label={label}
        onFocus={(e) => {
          readPos(e.currentTarget.getBoundingClientRect());
          setShowTip(true);
        }}
        onBlur={() => setShowTip(false)}
      >
        {number}
      </button>
      {showTip &&
        tipPos &&
        createPortal(
          <div
            className="hover-teaser"
            style={{ top: tipPos.top, left: tipPos.left }}
            onMouseEnter={() => window.clearTimeout(hideTimer.current)}
            onMouseLeave={() => setShowTip(false)}
          >
            {children}
          </div>,
          document.body,
        )}
    </span>
  );
}

function ClaimEntry({
  claim,
  getClaim,
  onOpenClaim,
}: {
  claim: Claim;
  getClaim: (n: number) => Claim | undefined;
  onOpenClaim: (claim: Claim) => void;
}) {
  return (
    <div className="claim-entry">
      <p className="claim-text">
        {renderClaimText(claim.claim, getClaim)}{' '}
        {claim.sources.length === 0 && (
          <span className="notes">No sources recorded</span>
        )}
      </p>
      <p className="claim-summary-row">
        <button
          type="button"
          className="claim-summary-link"
          onClick={() => onOpenClaim(claim)}
        >
          {shortSummary(claim.claim)} — click for confidence analysis
        </button>
      </p>
    </div>
  );
}

interface DigestTooltip {
  n: number;
  title: string;
  domain: string;
  url?: string;
  bias: string;
  factuality: string;
  author: string;
  authorNotes: string;
  top: number;
  left: number;
}

interface DigestModal {
  n: number;
  title: string;
  domain: string;
  url?: string;
  bias: string;
  biasNotes: string;
  factuality: string;
  author: string;
  authorNotes: string;
}

// Server-rendered digest body: `content_html` carries markdown-converted HTML
// with hoverable <sup class="citation"> markers. The teaser tooltip is driven
// by delegated hover/focus/click events on the markers' data attributes and
// is positioned at the pointer so it stays near the text being read.
function DigestArticle({ summary }: { summary: Summary }) {
  const [tooltip, setTooltip] = useState<DigestTooltip | null>(null);
  const [modal, setModal] = useState<DigestModal | null>(null);
  const closeDigestModal = useCallback(() => setModal(null), []);
  useEscapeKey(closeDigestModal, modal !== null);
  const hideTimer = useRef<number | undefined>(undefined);

  const readMarker = (el: HTMLElement) => {
    window.clearTimeout(hideTimer.current);
    const src = summary.sources[Number(el.dataset.cite) - 1];
    const rect = el.getBoundingClientRect();
    const width = 320;
    let left = rect.left + rect.width / 2 - width / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
    // Prefer below the marker; flip above when there's no room.
    let top = rect.bottom + 8;
    if (top + 150 > window.innerHeight) {
      top = Math.max(8, rect.top - 84);
    }
    setTooltip({
      n: Number(el.dataset.cite),
      title: el.dataset.title || el.dataset.domain || 'Source',
      domain: el.dataset.domain || '',
      url: el.dataset.url || src?.url,
      bias: el.dataset.bias || 'unknown',
      factuality: el.dataset.factuality || 'unknown',
      author: src?.author || '',
      authorNotes: src?.author_notes || '',
      top,
      left,
    });
  };

  const hideSoon = () => {
    window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      setTooltip(null);
      hideTimer.current = undefined;
    }, 120);
  };

  // React focus events bubble through the React tree, not the DOM, so tabbing
  // out of the portalled tooltip does not trigger the <article>'s onBlur (the
  // portal's React parent is digest-wrap). Watch document focus while the
  // tooltip is open and close it once focus leaves both the tooltip and any
  // citation marker (React's onFocus may have just opened it from a marker).
  useEffect(() => {
    if (!tooltip) return;
    const focusInHandler = () => {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = undefined;
      const el = document.activeElement;
      if (
        !(el instanceof HTMLElement) ||
        el.closest('.digest-tooltip') ||
        el.closest('sup.citation[data-cite]')
      ) {
        return;
      }
      setTooltip(null);
    };
    document.addEventListener('focusin', focusInHandler);
    return () => {
      document.removeEventListener('focusin', focusInHandler);
      window.clearTimeout(hideTimer.current);
      hideTimer.current = undefined;
    };
  }, [tooltip !== null]);

  const showModalForMarker = (el: HTMLElement | null) => {
    if (!el) return;
    const n = Number(el.dataset.cite);
    const src = summary.sources[n - 1];
    setModal({
      n,
      title: el.dataset.title || el.dataset.domain || 'Source',
      domain: el.dataset.domain || '',
      url: el.dataset.url || src?.url,
      bias: el.dataset.bias || 'unknown',
      biasNotes: src?.bias?.notes || '',
      factuality: el.dataset.factuality || 'unknown',
      author: src?.author || '',
      authorNotes: src?.author_notes || '',
    });
    setTooltip(null);
  };

  const openModal = (e: MouseEvent) => {
    const el = (e.target as HTMLElement).closest<HTMLElement>(
      'sup.citation[data-cite]',
    );
    showModalForMarker(el);
  };

  // The server-rendered <sup> marker is not a <button>, so Enter/Space on a
  // focused marker must be translated into the same modal-opening action.
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const el = (e.target as HTMLElement).closest<HTMLElement>(
      'sup.citation[data-cite]',
    );
    if (!el) return;
    e.preventDefault();
    showModalForMarker(el);
  };

  if (!summary.content_html) {
    // Fallback for rows predating server-side rendering: plain text block.
    return (
      <article className="digest">
        {summary.content || 'No digest text was recorded.'}
      </article>
    );
  }

  return (
    <div className="digest-wrap">
      <article
        className="digest"
        dangerouslySetInnerHTML={{ __html: summary.content_html }}
        onMouseOver={(e) => {
          const el = (e.target as HTMLElement).closest<HTMLElement>(
            'sup.citation[data-cite]',
          );
          if (el) readMarker(el);
        }}
        onMouseOut={hideSoon}
        onFocus={(e) => {
          const el = (e.target as HTMLElement).closest?.(
            'sup.citation[data-cite]',
          ) as HTMLElement | null;
          if (el) readMarker(el);
        }}
        onBlur={(e) => {
          // Keep the tooltip alive when a pointer-triggered click moves focus
                  // into the portal so the hint button's click is not lost.
          const next = e.relatedTarget as HTMLElement | null;
          if (next && next.closest('.digest-tooltip')) return;
          setTooltip(null);
        }}
        onClick={openModal}
        onKeyDown={onKeyDown}
      />
      {tooltip &&
        createPortal(
          <div
            className="digest-tooltip"
            role="dialog"
            aria-label={`Source ${tooltip.n}: ${tooltip.title}`}
            style={{ top: tooltip.top, left: tooltip.left }}
            onMouseEnter={() => {
              window.clearTimeout(hideTimer.current);
              hideTimer.current = undefined;
            }}
            onMouseLeave={hideSoon}
          >
            <span className="src-title">
              [{tooltip.n}] {tooltip.title}
            </span>
            <span className="src-line">
              {tooltip.domain && (
                <a
                  href={tooltip.url || `https://${tooltip.domain}`}
                  rel="noreferrer"
                  target="_blank"
                >
                  {tooltip.domain}
                </a>
              )}
              <BiasBadge
                bias={tooltip.bias}
                title={`Bias: ${biasLabel(tooltip.bias)}`}
              />
              <span className="factuality">{tooltip.factuality} factuality</span>
            </span>
            <span className="src-author">
              {tooltip.author ? `By ${tooltip.author}` : 'Author not recorded'}
            </span>
            <button
              type="button"
              className="teaser-hint"
              onClick={() =>
                showModalForMarker(
                  document.body.querySelector<HTMLElement>(
                    `sup.citation[data-cite="${tooltip.n}"]`,
                  ),
                )
              }
            >
              Click for publisher &amp; author details
            </button>
          </div>,
          document.body,
        )}
      {modal &&
        createPortal(
          <div
            className="modal-backdrop"
            onClick={() => setModal(null)}
          >
            <div
              className="modal-panel"
              role="dialog"
              aria-modal="true"
              aria-label={`Source ${modal.n}: publisher and author details`}
              onClick={(e) => e.stopPropagation()}
            >
              <button
                type="button"
                className="modal-close"
                aria-label="Close"
                onClick={() => setModal(null)}
              >
                ×
              </button>
              <h2 className="modal-title">
                [{modal.n}] {modal.title}
              </h2>
              <span className="src-line">
                <a
                  href={modal.url || `https://${modal.domain}`}
                  rel="noreferrer"
                  target="_blank"
                >
                  {modal.domain}
                </a>
                <BiasBadge
                  bias={modal.bias}
                  title={`Bias: ${biasLabel(modal.bias)}`}
                />
                <span className="factuality">
                  {modal.factuality} factuality
                </span>
              </span>
              <h3>Publisher &amp; author assessment</h3>
              <p>
                {modal.biasNotes ||
                  'No bias notes were recorded for this source.'}
              </p>
              <h3>Author</h3>
              <p>
                {modal.author ? (
                  <>
                    By {modal.author}
                    {modal.authorNotes ? <> — {modal.authorNotes}</> : null}
                  </>
                ) : (
                  'Author not recorded for this source.'
                )}
              </p>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}

// Escape-to-close shared by the claim and source detail modals; only listens
// while the modal is open.
function useEscapeKey(onClose: () => void, enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    function onKey(e: globalThis.KeyboardEvent) {
      if (e.key === 'Escape') onClose();
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose, enabled]);
}

function ClaimModal({
  claim,
  onClose,
}: {
  claim: Claim;
  onClose: () => void;
}) {
  useEscapeKey(onClose, true);

  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Claim confidence analysis"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          className="modal-close"
          aria-label="Close"
          onClick={onClose}
        >
          ×
        </button>
        <h2 className="modal-title">{claim.claim}</h2>
        <h3>Confidence analysis</h3>
        <p>
          {confidenceLabel(claim.confidence)} —{' '}
          {claim.reasoning ||
            'no explanation was recorded for this claim.'}
        </p>
        <h3>Supporting sources</h3>
        {claim.sources.length > 0 ? (
          claim.sources.map((s, i) => (
            <div className="claim-detail-source" key={`${s.domain}-${i}`}>
              <SourceDetails src={s} />
            </div>
          ))
        ) : (
          <p className="notes">No sources recorded</p>
        )}
      </div>
    </div>,
    document.body,
  );
}

export default function SummaryPage() {
  const { id } = useParams();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState('');
  const [openClaim, setOpenClaim] = useState<Claim | null>(null);

  useEffect(() => {
    if (!id) return;
    api
      .summary(Number(id))
      .then(setSummary)
      .catch((e: Error) => setError(e.message));
  }, [id]);

  if (error) {
    return (
      <div>
        <h1>Digest</h1>
        <div className="banner" role="alert">
          {error}. The digest may have been deleted — check the dashboard for
          recent digests.
        </div>
        <Link to="/">Back to dashboard</Link>
      </div>
    );
  }
  if (!summary) {
    return (
      <div>
        <h1>Digest</h1>
        <p className="lede">Loading digest…</p>
      </div>
    );
  }

  return (
    <div>
      <h1>Digest #{summary.id}</h1>
      <p className="lede">Generated {summary.generated_at}</p>

      <DigestArticle summary={summary} />

      {summary.agreed_claims.length > 0 && (
        <>
          <h2>Checked claims</h2>
          <p className="lede">
            Each claim passed a skeptical second pass. Hover a citation for a
            short source summary; click any summary or citation for the full
            confidence analysis and source details.
          </p>
          {summary.agreed_claims.map((claim, i) => (
            <ClaimEntry
              key={i}
              claim={claim}
              getClaim={(n) => summary.agreed_claims[n - 1]}
              onOpenClaim={setOpenClaim}
            />
          ))}
        </>
      )}

      <h2>Sources</h2>
      {summary.sources.length === 0 ? (
        <div className="empty">No sources were recorded for this digest.</div>
      ) : (
        <ul className="recent-list">
          {summary.sources.map((s, i) => (
            <li key={`${s.domain}-${i}`}>
              <a href={`https://${s.domain}`} rel="noreferrer" target="_blank">
                {s.domain}
              </a>
              <BiasBadge bias={s.bias?.bias} />
              {s.author && (
                <span className="notes">
                  By {s.author}
                  {s.author_notes ? ` — ${s.author_notes}` : ''}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}

      {openClaim && (
        <ClaimModal claim={openClaim} onClose={() => setOpenClaim(null)} />
      )}
    </div>
  );
}