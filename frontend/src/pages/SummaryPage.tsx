import { useEffect, useState, type MouseEvent, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import BiasBadge from '../BiasBadge';
import Popover from '../Popover';
import type { Claim, ClaimSource, Summary } from '../types';

function confidenceLabel(c?: number): string {
  if (c === undefined || c === null) return 'Confidence not recorded';
  const pct = Math.round(c * 100);
  if (pct >= 75) return `High confidence (${pct}%)`;
  if (pct >= 45) return `Moderate confidence (${pct}%)`;
  return `Low confidence (${pct}%)`;
}

function SourceListItem({ src }: { src: ClaimSource }) {
  return (
    <li>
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
        {src.bias?.media_bias_factuality_rating && (
          <span className="factuality">
            {src.bias.media_bias_factuality_rating} factuality
          </span>
        )}
      </span>
      {src.bias?.notes && <span className="notes">{src.bias.notes}</span>}
    </li>
  );
}

// Renders claim text, splitting `[n]` citation markers into popovers that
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
          label={`Claim ${n} — show details`}
          claim={target}
        />
      );
    }
    return <span key={i}>{part}</span>;
  });
}

function ClaimCitationPopover({ claim }: { claim: Claim }) {
  return (
    <>
      <h3>{confidenceLabel(claim.confidence)}</h3>
      <p className="blurb">
        {claim.reasoning ||
          'The digest for this claim was generated before confidence explanations were recorded.'}
      </p>
      <h3>Supporting sources</h3>
      {claim.sources.length > 0 ? (
        <ul>
          {claim.sources.map((s, i) => (
            <SourceListItem key={`${s.domain}-${i}`} src={s} />
          ))}
        </ul>
      ) : (
        <p className="notes">No sources recorded</p>
      )}
    </>
  );
}

// Superscript numeric marker `[n]` that opens a popover via a real button so
// keyboard focus works through the existing Popover focus handling.
function CitationMarker({
  number,
  label,
  claim,
}: {
  number: number;
  label: string;
  claim: Claim;
}) {
  return (
    <Popover
      label={
        <button type="button" className="citation" aria-label={label}>
          {number}
        </button>
      }
    >
      <ClaimCitationPopover claim={claim} />
    </Popover>
  );
}

function ClaimEntry({
  claim,
  getClaim,
}: {
  claim: Claim;
  getClaim: (n: number) => Claim | undefined;
}) {
  return (
    <div className="claim-entry">
      <p className="claim-text">
        {renderClaimText(claim.claim, getClaim)}{' '}
        {claim.sources.map((_, si) => (
          <CitationMarker
            key={si}
            number={si + 1}
            label={`Source ${si + 1} of ${claim.sources.length} for this claim`}
            claim={claim}
          />
        ))}{' '}
        {claim.sources.length === 0 && (
          <span className="notes">No sources recorded</span>
        )}
      </p>
    </div>
  );
}

interface DigestTooltip {
  n: number;
  title: string;
  domain: string;
  bias: string;
  factuality: string;
}

// Server-rendered digest body: `content_html` carries markdown-converted HTML
// with hoverable <sup class="citation"> markers. The tooltip is driven by
// delegated hover/focus events on the markers' data attributes.
function DigestArticle({ summary }: { summary: Summary }) {
  const [tooltip, setTooltip] = useState<DigestTooltip | null>(null);

  const readMarker = (e: MouseEvent) => {
    const el = (e.target as HTMLElement).closest<HTMLElement>(
      'sup.citation[data-cite]',
    );
    if (!el) {
      setTooltip(null);
      return;
    }
    setTooltip({
      n: Number(el.dataset.cite),
      title: el.dataset.title || el.dataset.domain || 'Source',
      domain: el.dataset.domain || '',
      bias: el.dataset.bias || 'unknown',
      factuality: el.dataset.factuality || 'unknown',
    });
  };

  if (!summary.content_html) {
    // Fallback for rows predating server-side rendering: plain text block.
    return (
      <article
        className="digest"
        onMouseOver={readMarker}
        onMouseOut={() => setTooltip(null)}
        onFocus={() => setTooltip(null)}
      >
        {summary.content || 'No digest text was recorded.'}
      </article>
    );
  }

  return (
    <div className="digest-wrap">
      <article
        className="digest"
        dangerouslySetInnerHTML={{ __html: summary.content_html }}
        onMouseOver={readMarker}
        onMouseOut={() => setTooltip(null)}
        onFocus={() => setTooltip(null)}
      />
      {tooltip && (
        <div className="digest-tooltip" role="tooltip">
          <span className="src-title">
            [{tooltip.n}] {tooltip.title}
          </span>
          <span className="src-line">
            {tooltip.domain && (
              <a href={`https://${tooltip.domain}`} rel="noreferrer" target="_blank">
                {tooltip.domain}
              </a>
            )}
            <span className="factuality">{tooltip.bias}</span>
            <span className="factuality">{tooltip.factuality} factuality</span>
          </span>
        </div>
      )}
    </div>
  );
}

export default function SummaryPage() {
  const { id } = useParams();
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState('');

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
            Each claim passed a skeptical second pass. Hover over the source
            list (or focus it with the keyboard) to see where it came from and
            why the confidence rating is what it is.
          </p>
          {summary.agreed_claims.map((claim, i) => (
            <ClaimEntry
              key={i}
              claim={claim}
              getClaim={(n) => summary.agreed_claims[n - 1]}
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
    </div>
  );
}