import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom';
import './styles.css';
import Dashboard from './pages/Dashboard';
import PromptForm from './pages/PromptForm';
import SummaryPage from './pages/SummaryPage';
import SourcesPage from './pages/SourcesPage';
import SettingsPage from './pages/SettingsPage';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <div className="shell">
        <header className="masthead">
          <NavLink to="/" className="wordmark">
            The Ledger
          </NavLink>
          <nav aria-label="Main">
            <NavLink to="/" end>
              Dashboard
            </NavLink>
            <NavLink to="/sources">Sources</NavLink>
            <NavLink to="/settings">Settings</NavLink>
          </nav>
        </header>
        <main className="content">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/prompts/new" element={<PromptForm />} />
            <Route path="/prompts/:id/edit" element={<PromptForm />} />
            <Route path="/summaries/:id" element={<SummaryPage />} />
            <Route path="/sources" element={<SourcesPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </main>
        <footer className="colophon">
          Digests assembled from public sources, each claim checked against a
          skeptical second pass.
        </footer>
      </div>
    </BrowserRouter>
  </StrictMode>,
);