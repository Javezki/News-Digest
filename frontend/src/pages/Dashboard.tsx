import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../api';
import type { Dashboard as DashboardData, RunEvent } from '../types';

export default function Dashboard() {
  const navigate = useNavigate();
  const [data, setData] = useState<DashboardData | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [runningId, setRunningId] = useState<number | null>(null);
  const [progressEvents, setProgressEvents] = useState<RunEvent[]>([]);
  // Polling only lives while the page is mounted; a stale poll after
  // unmount must not touch state or keep requesting.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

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
    setProgressEvents([]);
    try {
      const started = await api.startRun(id);
      await pollRun(started.run_id);
    } catch (e) {
      if (alive.current) {
        setError((e as Error).message);
        setRunningId(null);
      }
    }
  }

  // Poll the run record ~1s until it finishes, rendering events as they
  // arrive. Resolves on done/error; throws only for polling/transport
  // failures (the run record's own error surfaces via run.error).
  async function pollRun(runId: string) {
    for (;;) {
      if (!alive.current) return;
      const record = await api.getRun(runId);
      setProgressEvents(record.events);
      if (record.status === 'done') {
        if (record.summary_id !== null) {
          setNotice(`Digest #${record.summary_id} is ready — opening it…`);
          navigate(`/summaries/${record.summary_id}`);
        } else {
          setNotice('Digest generated. It is listed under recent digests.');
        }
        load();
        break;
      }
      if (record.status === 'error') {
        setError(record.error || 'The run failed without a recorded error.');
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    if (alive.current) setRunningId(null);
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

      {runningId !== null && (
        <div className="banner run-progress" role="status" aria-live="polite">
          <strong>Run in progress…</strong>
          {progressEvents.length === 0 ? (
            <p className="notes">Waiting for the first update…</p>
          ) : (
            <ul className="run-events">
              {progressEvents.map((ev) => (
                <li key={ev.seq}>
                  <span className="stage">{ev.stage}</span>{' '}
                  <span className="msg">{ev.message}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="heading-row">
        <h2>Topics</h2>{' '}
        <Link className="primary link-button" to="/prompts/new">
          New topic
        </Link>
      </div>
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