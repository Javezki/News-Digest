import { Fragment } from 'react';
import type { ReactNode } from 'react';
import BiasBadge from './BiasBadge';
import Popover from './Popover';
import type { SummarySource } from './types';

// Renders a digest that mixes markdown formatting with inline numeric
// citations like [1], [2][3] or [1, 2]. Citations resolve against the
// digest's source list (1-based, matching the numbered article listing
// given to the summarizer) and render as hoverable source + bias
// popovers. Content that does not parse as markdown renders as plain text.

const HEADING_RE = /^(#{1,6})\s+(.*)$/;
const INLINE_MD_RE =
  /(\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|_[^_\n]+_|`[^`\n]+`|\[[^\]\n]*\]\([^)\n]+\))/;
const CITATION_RE = /(?:\[\d+(?:\s*,\s*\d+)*\]\s*)+/g;
const LINK_RE = /^\[([^\]]*)\]\(([^)\s]+)\)$/;

interface Ctx {
  byNumber: Map<number, SummarySource>;
}

const SOURCE_CTX: Ctx = { byNumber: new Map() };

function Cited({ nums }: { nums: number[] }) {
  return (
    <Popover label={<span className="citation-label">[{nums.join(', ')}]</span>}>
      <h3>{nums.length > 1 ? 'Cited sources' : 'Cited source'}</h3>
      <ul>
        {nums.map((n) => {
          const src = SOURCE_CTX.byNumber.get(n);
          return (
            <li key={n}>
              <span className="src-title">
                {src?.url ? (
                  <a href={src.url} rel="noreferrer" target="_blank">
                    {src.title || src.domain}
                  </a>
                ) : (
                  src?.title || src?.domain || `Source ${n}`
                )}
              </span>
              <span className="src-line">
                <BiasBadge bias={src?.bias?.bias} />
                {src?.bias?.media_bias_factuality_rating && (
                  <span className="factuality">
                    {src.bias.media_bias_factuality_rating} factuality
                  </span>
                )}
                {src?.bias?.notes && (
                  <span className="notes">{src.bias.notes}</span>
                )}
              </span>
            </li>
          );
        })}
      </ul>
    </Popover>
  );
}

function renderWithCitations(text: string, keyPrefix: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let k = 0;
  CITATION_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = CITATION_RE.exec(text)) !== null) {
    if (m.index > last)
      out.push(...renderWithCitations(text.slice(last, m.index), `nested-${k++}`));
    const nums = Array.from(
      new Set((m[0].match(/\d+/g) ?? []).map((d) => parseInt(d, 10))),
    ).filter((n) => SOURCE_CTX.byNumber.has(n));
    if (nums.length > 0) {
      out.push(<Cited key={`${keyPrefix}-cite-${k++}`} nums={nums} />);
    } else {
      out.push(m[0]);
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(...renderInline(text.slice(last)));
  return out;
}

function renderInline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let rest = text;
  let k = 0;
  INLINE_MD_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = INLINE_MD_RE.exec(rest)) !== null) {
    if (m.index > 0)
      out.push(...renderWithCitations(rest.slice(0, m.index), `ia${k++}`));
    const token = m[0];
    const link = LINK_RE.exec(token);
    if (link) {
      out.push(
        <a key={k++} href={link[2]} rel="noreferrer" target="_blank">
          {link[1]}
        </a>,
      );
    } else if (token.startsWith('**') || token.startsWith('__')) {
      out.push(<strong key={k++}>{token.slice(2, -2)}</strong>);
    } else if (
      (token.startsWith('*') || token.startsWith('_')) &&
      token.length > 2
    ) {
      out.push(<em key={k++}>{token.slice(1, -1)}</em>);
    } else {
      out.push(<code key={k++}>{token.slice(2, -2) || token}</code>);
    }
    rest = rest.slice(m.index + token.length);
    INLINE_MD_RE.lastIndex = 0;
  }
  if (rest) out.push(...renderWithCitations(rest, `iz${k++}`));
  return out;
}

function renderBlocks(lines: string[]): ReactNode[] {
  const out: ReactNode[] = [];
  let i = 0;
  let k = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const heading = HEADING_RE.exec(line);
    if (heading) {
      // Shift down one level: the digest sits inside an <article> under <h1>/<h2>.
      const level = Math.min(heading[1].length + 1, 6);
      const Tag = `h${level}` as keyof JSX.IntrinsicElements;
      out.push(<Tag key={`b-${k++}`}>{renderInline(heading[2].trim())}</Tag>);
      i += 1;
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ''));
        i += 1;
      }
      out.push(
        <ul key={`b-${k++}`}>
          {items.map((item, j) => (
            <li key={j}>{renderInline(item)}</li>
          ))}
        </ul>,
      );
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ''));
        i += 1;
      }
      out.push(
        <ol key={`b-${k++}`}>
          {items.map((item, j) => (
            <li key={j}>{renderInline(item)}</li>
          ))}
        </ol>,
      );
      continue;
    }
    const para: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !HEADING_RE.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i])
    ) {
      para.push(lines[i]);
      i += 1;
    }
    out.push(<p key={`b-${k++}`}>{renderInline(para.join('\n'))}</p>);
  }
  return out;
}

export default function DigestBody({
  content,
  sources,
}: {
  content: string;
  sources: SummarySource[];
}) {
  SOURCE_CTX.byNumber = new Map();
  sources.forEach((s, i) => {
    SOURCE_CTX.byNumber.set(i + 1, s);
  });
  return <Fragment>{renderBlocks(content.split(/\r?\n/))}</Fragment>;
}