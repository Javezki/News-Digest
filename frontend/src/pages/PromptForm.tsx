import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../api';

export default function PromptForm() {
  const { id } = useParams();
  const isEdit = id !== undefined;
  const navigate = useNavigate();

  const [topic, setTopic] = useState('');
  const [runTime, setRunTime] = useState('09:00');
  const [enabled, setEnabled] = useState(true);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [loaded, setLoaded] = useState(!isEdit);

  useEffect(() => {
    if (!isEdit) return;
    api
      .getPrompt(Number(id))
      .then((p) => {
        setTopic(p.topic);
        setRunTime(p.run_time);
        setEnabled(p.enabled);
        setLoaded(true);
      })
      .catch((e: Error) => setError(e.message));
  }, [id, isEdit]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError('');
    try {
      if (isEdit) {
        await api.updatePrompt(Number(id), topic, runTime, enabled);
      } else {
        await api.createPrompt(topic, runTime, enabled);
      }
      navigate('/');
    } catch (err) {
      setError((err as Error).message);
      setSaving(false);
    }
  }

  return (
    <div>
      <h1>{isEdit ? 'Edit topic' : 'New topic'}</h1>
      <p className="lede">
        A topic is a news theme. The app searches for matching articles and
        runs a digest on the schedule below.
      </p>

      {error && (
        <div className="banner" role="alert">
          {error}. Run time must look like 09:00 (24-hour clock).
        </div>
      )}

      {loaded ? (
        <form onSubmit={onSubmit}>
          <div className="field">
            <label htmlFor="topic">Topic</label>
            <input
              id="topic"
              type="text"
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="e.g. renewable energy policy"
              required
              autoFocus
            />
          </div>
          <div className="field">
            <label htmlFor="run-time">Daily run time</label>
            <input
              id="run-time"
              type="time"
              value={runTime}
              onChange={(e) => setRunTime(e.target.value)}
              required
            />
          </div>
          <label className="checkline">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            Run this topic on schedule
          </label>
          <div className="form-actions">
            <button className="primary" type="submit" disabled={saving}>
              {saving ? 'Saving…' : isEdit ? 'Save changes' : 'Create topic'}
            </button>
            <Link to="/">Cancel</Link>
          </div>
        </form>
      ) : (
        <p className="lede">Loading…</p>
      )}
    </div>
  );
}