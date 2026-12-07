import { FormEvent, useEffect, useState } from 'react';
import { api } from '../api';
import type { Settings } from '../types';

const FIELDS: { key: keyof Settings; label: string; hint: string }[] = [
  {
    key: 'searxng_url',
    label: 'SearXNG URL',
    hint: 'Base URL of your self-hosted SearXNG instance, with the json format enabled.',
  },
  {
    key: 'openai_api_key',
    label: 'OpenAI API key',
    hint: 'Used for ranking, research, critique, and bias assessment.',
  },
  {
    key: 'openai_base_url',
    label: 'OpenAI base URL',
    hint: 'Optional. Only needed for OpenAI-compatible endpoints.',
  },
  {
    key: 'chat_model',
    label: 'Chat model',
    hint: 'Model used for the digest pipeline.',
  },
  {
    key: 'embedding_model',
    label: 'Embedding model',
    hint: 'Model used for article similarity.',
  },
];

const AGGRESSIVENESS_LEVELS = ['low', 'medium', 'high'] as const;

export default function SettingsPage() {
  const [values, setValues] = useState<Settings | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api
      .getSettings()
      .then(setValues)
      .catch((e: Error) => setError(e.message));
  }, []);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!values) return;
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const saved = await api.saveSettings(values);
      setValues(saved);
      setNotice('Settings saved.');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div>
      <h1>Settings</h1>
      <p className="lede">
        Connection details for the search and language services the digest
        pipeline uses.
      </p>

      {error && (
        <div className="banner" role="alert">
          {error}. Check the value and try again.
        </div>
      )}
      {notice && (
        <div className="banner ok" role="status">
          {notice}
        </div>
      )}

      {values === null && !error && <p className="lede">Loading settings…</p>}
      {values && (
        <form onSubmit={onSubmit}>
          {FIELDS.map(({ key, label, hint }) => (
            <div className="field" key={key}>
              <label htmlFor={key}>{label}</label>
              <input
                id={key}
                type={key === 'openai_api_key' ? 'password' : 'text'}
                value={values[key]}
                onChange={(e) =>
                  setValues({ ...values, [key]: e.target.value })
                }
              />
              <span className="notes">{hint}</span>
            </div>
          ))}
          <div className="field">
            <label htmlFor="search_aggressiveness">Search aggressiveness</label>
            <select
              id="search_aggressiveness"
              value={values.search_aggressiveness ?? 'medium'}
              onChange={(e) =>
                setValues({ ...values, search_aggressiveness: e.target.value })
              }
            >
              {AGGRESSIVENESS_LEVELS.map((level) => (
                <option key={level} value={level}>
                  {level}
                </option>
              ))}
            </select>
            <span className="notes">
              How hard the pipeline searches: low is quick and narrow, medium is
              the default, high casts a wider net with more loop iterations.
            </span>
          </div>
          <div className="form-actions">
            <button className="primary" type="submit" disabled={saving}>
              {saving ? 'Saving…' : 'Save settings'}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}