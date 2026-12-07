import { useCallback, useEffect, useState } from 'react';
import { api } from '../api';
import BiasBadge from '../BiasBadge';
import type { SourceRow } from '../types';

function Factuality({ rating }: { rating?: string }) {
  if (!rating) return <span className="notes">—</span>;
  const cls = rating === 'high' ? ' high' : rating === 'low' ? ' low' : '';
  return (
    <span className={`factuality${cls}`}>
      {rating === 'high'
        ? 'High factuality'
        : rating === 'mixed'
          ? 'Mixed factuality'
          : rating === 'low'
            ? 'Low factuality'
            : 'Unknown'}
    </span>
  );
}

export default function SourcesPage() {
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .sources()
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(load, [load]);

  async function toggleExclude(row: SourceRow) {
    setBusy(row.domain);
    setError('');
    try {
      await api.setExcluded(row.domain, !row.excluded);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function reassess(domain: string) {
    setBusy(domain);
    setError('');
    try {
      await api.assess(domain);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <h1>Sources</h1>
      <p className="lede">
        Outlets the app has seen, with their assessed political bias and
        factuality. Excluded outlets are skipped in future digests.
      </p>

      {error && (
        <div className="banner" role="alert">
          {error}. Try again, or check the app settings.
        </div>
      )}

      {rows === null && !error && <p className="lede">Loading sources…</p>}
      {rows && rows.length === 0 && (
        <div className="empty">
          No sources recorded yet. Run a digest and the outlets it used will
          appear here.
        </div>
      )}

      {rows && rows.length > 0 && (
        <table className="source-table">
          <thead>
            <tr>
              <th>Outlet</th>
              <th>Bias</th>
              <th>Factuality</th>
              <th>Owner</th>
              <th>Funding</th>
              <th className="notes-col">Notes</th>
              <th className="actions"> </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.domain} className={row.excluded ? 'excluded' : ''}>
                <td>{row.domain}</td>
                <td>
                  <BiasBadge bias={row.bias?.bias} />
                </td>
                <td>
                  <Factuality rating={row.bias?.media_bias_factuality_rating} />
                </td>
                <td className="notes">{row.bias?.owner || '—'}</td>
                <td className="notes">{row.bias?.funding || '—'}</td>
                <td className="notes-col notes">{row.bias?.notes || '—'}</td>
                <td className="actions">
                  <button
                    onClick={() => reassess(row.domain)}
                    disabled={busy === row.domain}
                    title="Ask the model to reassess this outlet"
                  >
                    Re-assess
                  </button>{' '}
                  <button onClick={() => toggleExclude(row)} disabled={busy === row.domain}>
                    {row.excluded ? 'Include' : 'Exclude'}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}