import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../api';
import BiasBadge from '../BiasBadge';
import DigestBody from '../DigestBody';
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

function ClaimEntry({ claim }: { claim: Claim }) {
  return (
    <div className="claim-entry">
      <p className="claim-text">
        {claim.claim}{' '}
        <Popover
          label={
            claim.sources.length > 0 ? (
              <button
                type="button"
                className="popover-trigger"
                aria-label={`Show sources for this claim`}
              >
                {claim.sources.map((s, i) => (
                  <span key={`${s.domain}-${i}`}>
                    {i > 0 ? ', ' : ''}
                    {s.domain}
                  </span>
                ))}
              </button>
            ) : (
              <span className="notes">No sources recorded</span>
            )
          }
        >
          <h3>Why this confidence</h3>
          <p className="blurb">
            {claim.reasoning ||
              'The digest for this claim was generated before confidence explanations were recorded.'}
          </p>
          <h3>{confidenceLabel(claim.confidence)}</h3>
          <h3>Supporting sources</h3>
          <ul>
            {claim.sources.map((s, i) => (
              <SourceListItem key={`${s.domain}-${i}`} src={s} />
            ))}
          </ul>
        </Popover>
      </p>
      <div className="claim-meta">
        <span className="confidence">{confidenceLabel(claim.confidence)}</span>
      </div>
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

      <article className="digest">
        {summary.content ? (
          <DigestBody content={summary.content} sources={summary.sources} />
        ) : (
          'No digest text was recorded.'
        )}
      </article>

      {summary.agreed_claims.length > 0 && (
        <>
          <h2>Checked claims</h2>
          <p className="lede">
            Each claim passed a skeptical second pass. Hover over the source
            list (or focus it with the keyboard) to see where it came from and
            why the confidence rating is what it is.
          </p>
          {summary.agreed_claims.map((claim, i) => (
            <ClaimEntry key={i} claim={claim} />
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
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}