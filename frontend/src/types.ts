// API shapes shared across pages.

export interface Bias {
  bias?: string; // far-left | left | center-left | center | center-right | right | far-right
  media_bias_factuality_rating?: string; // high | mixed | low | unknown
  notes?: string;
  owner?: string; // outlet ownership; absent on older rows
  funding?: string; // primary funding source; absent on older rows
}

export interface ClaimSource {
  domain: string;
  url?: string;
  title?: string;
  bias?: Bias;
  author?: string; // article author; absent on older rows
  author_notes?: string; // author qualifications; absent on older rows
}

export interface Claim {
  claim: string;
  confidence?: number;
  reasoning?: string;
  sources: ClaimSource[];
}

export interface SummarySource {
  domain: string;
  url?: string;
  bias?: Bias;
  author?: string; // article author; absent on older rows
  author_notes?: string; // author qualifications; absent on older rows
}

export interface Summary {
  id: number;
  prompt_id: number;
  generated_at: string;
  content: string;
  content_html?: string; // server-rendered markdown; absent on older rows
  agreed_claims: Claim[];
  sources: SummarySource[];
  rejected_claims: { claim: string; reason: string }[];
}

export interface PromptInfo {
  id: number;
  topic: string;
  run_time: string;
  enabled: boolean;
  created_at?: string;
}

export interface RecentSummary {
  id: number;
  prompt_id: number;
  topic: string;
  generated_at: string;
}

export interface Dashboard {
  prompts: PromptInfo[];
  recent_summaries: RecentSummary[];
}

export interface SourceRow {
  domain: string;
  bias?: Bias;
  excluded: boolean;
}

export interface Settings {
  searxng_url: string;
  openai_api_key: string;
  openai_base_url: string;
  chat_model: string;
  embedding_model: string;
}

export interface DigestResult {
  agreed_claims: Claim[];
  summary: string;
  rejected_claims: { claim: string; reason: string }[];
}