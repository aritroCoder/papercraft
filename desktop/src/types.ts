export interface Tag {
  id: number;
  name: string;
  color: string;
  count?: number;
  progress?: boolean;
}

export interface Paper {
  path: string;
  name: string;
  title: string;
  authors: string;
  year: string;
  abstract: string;
  pages: number;
  size: number;
  mtime: number;
  status: string;
  detail: string;
  page: number;
  doi: string;
  seed: boolean;
  tags: Tag[];
}

export interface LibraryState {
  root: string;
  papers: Paper[];
  tags: Tag[];
  recent: string[];
  indexing: boolean;
}

export interface Note {
  id: number;
  root: string;
  section: string;
  title: string;
  body: string;
  ink: string;
  updated: number;
}

export interface Quote {
  paper_id?: string;
  title?: string;
  page?: number;
  text: string;
  path?: string;
  markdown?: string;
  conversation_id?: string;
  message_index?: number;
  role?: string;
  sources?: Source[];
}

export interface ToolEvent {
  id: string;
  tool: string;
  label: string;
  state: 'running' | 'done' | 'partial' | 'error';
  detail: string;
}

export interface Source {
  paper_id: string;
  path: string;
  title: string;
  pages: number[];
}

export interface Turn {
  question: string;
  quote: Quote | null;
  answer?: string;
  state: 'pending' | 'complete' | 'error' | 'cancelled' | 'interrupted';
  error?: string;
  tools: ToolEvent[];
  sources?: Source[];
  context?: string;
  model?: string;
  connection?: string;
  selected_source_paths?: string[];
}

export interface Conversation {
  id: string;
  title: string;
  manual: number;
  draft: string;
  quote: Quote | null;
  updated: number;
  last_question?: string | null;
}

export interface Connection {
  id: string;
  name: string;
  region: string;
  auth: 'profile' | 'api_key' | 'access_keys';
  profile: string;
  model: string;
  temperature: number | null;
  max_tokens: number | null;
  max_iterations: number;
  additional: string;
  session_only: boolean;
  hasSecrets?: boolean;
}

export interface Reference {
  id: string;
  title: string;
  authors: string;
  year: string;
  abstract: string;
  doi: string;
  pdf_url: string;
  local_paths: string[];
  detail: string;
  needs_doi: boolean;
  source: string;
  openalex_id: string;
  preview_url: string;
  landing_url: string;
  venue: string;
  citation: string;
  lookup_status: string;
  references_status: string;
  publication_type: string;
  publisher: string;
}

export type Decision = 'Unreviewed' | 'Included' | 'Maybe' | 'Excluded';

export interface ReviewEntry {
  source: number;
  key: string;
  decision: Decision;
  note: string;
  cited: boolean;
  paper: Reference;
}

export interface ReviewState {
  root: string;
  arxiv?: Record<string, string>;
  reviews: { id: number; name: string; total: number; reviewed: number }[];
  current: number | null;
  entries: ReviewEntry[];
  settings: Record<string, unknown>;
}

export interface Graph {
  nodes: Reference[];
  edges: [string, string][];
  levels: Record<string, number>;
  warnings: string[];
  depth: number;
  parentDepth: number;
  complete: boolean;
  truncated: boolean;
  saved: number | null;
  changed: boolean;
}

export interface Mark {
  id: string;
  page: number;
  kind: 'ink' | 'highlight';
  color: string;
  width: number;
  opacity: number;
  paths: [number, number][][];
  quads: [number, number][][];
}
