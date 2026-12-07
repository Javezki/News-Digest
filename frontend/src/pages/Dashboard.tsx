import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api';
import type { Dashboard as DashboardData } from '../types';

export default function Dashboard() {
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [runningId, setRunningId] = useState<number | null>(null);

  const load = useCallback(() => {
    api
      .dashboard()
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(load, [load]);

  async function toggle(id: number) {
    try {
      await api.togglePrompt(id);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function remove(id: number) {
    if (!window.confirm('Delete this prompt and its digest history?')) return;
    try {
      await api.deletePrompt(id);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function run(id: number) {
    setRunningId(id);
    setError('');
    setNotice('');
    try {
      const result = await api.runPrompt(id);
      setNotice(
        result.agreed_claims.length === 0
          ? 'The run finished but no claims passed the fact-check pass.'
          : 'Digest generated. It is listed under recent digests.',
      );
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunningId(null);
    }
  }

  return (
    <div>
      <h1>Dashboard</h1>
      <p className="lede">
        Your digest topics, the schedule each one runs on, and the most recent
        digests.
      </p>

      {error && (
        <div className="banner" role="alert">
          {error}. Check the app settings and try again.
        </div>
      )}
      {notice && (
        <div className="banner ok" role="status">
          {notice}
        </div>
      )}

      <h2>Topics</h2>
      {data === null && !error && <p className="lede">Loading topics…</p>}
      {data && data.prompts.length === 0 && (
        <div className="empty">
          No topics yet. Create one and the app will search, fact-check, and
          build a digest for it daily.{' '}
          <Link to="/prompts/new">Create your first topic</Link>
        </div>
      )}
      {data?.prompts.map((p) => (
        <div className="prompt-row" key={p.id}>
          <span className="topic">{p.topic}</span>
          <span className="meta">Daily at {p.run_time}</span>
          <label className="toggle">
            <input
              type="checkbox"
              checked={p.enabled}
              onChange={() => toggle(p.id)}
            />
            {p.enabled ? 'Enabled' : 'Paused'}
          </label>
          <button
            className="primary"
            onClick={() => run(p.id)}
            disabled={runningId === p.id}
          >
            {runningId === p.id ? 'Running…' : 'Run now'}
          </button>
          <Link to={`/prompts/${p.id}/edit`}>Edit</Link>
          <button className="danger" onClick={() => remove(p.id)}>
            Delete
          </button>
        </div>
      ))}

      <h2>Recent digests</h2>
      {data && data.recent_summaries.length === 0 && (
        <div className="empty">
          No digests yet. Use Run now on a topic above to generate one.
        </div>
      )}
      {data && data.recent_summaries.length > 0 && (
        <ul className="recent-list">
          {data.recent_summaries.map((s) => (
            <li key={s.id}>
              <Link to={`/summaries/${s.id}`}>
                {s.topic || `Digest #${s.id}`}
              </Link>
              <span className="when">{s.generated_at}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}