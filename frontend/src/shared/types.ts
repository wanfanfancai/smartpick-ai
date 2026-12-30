export interface Product {
  source?: "partner";
  observed?: number;
  id: number;
  v: number;
  name: string;
  color: string;
  tone: string;
  gb: number;
  chip: string;
  screen: number;
  weight: number;
  hours: number;
  lens: string;
  stock: number;
  price: number;
  base: number;
  discount: number;
  reason?: string;
}
export interface Shop {
  items: Product[];
  stores: string[];
  slots: string[];
  live: boolean;
  demo: boolean;
}
export interface Needs {
  budget?: number;
  capacity?: number;
  focus?: string;
  model?: string;
}
export interface Recommendation {
  needs: Needs;
  cards: { id: number; reason: string }[];
  response: string;
  source?: string;
  citation?: { body: string; url?: string | null } | null;
  retrieval?: string;
  mode: string;
}
export interface Visit {
  id: string;
  s: number;
  i: number;
  nick: string;
  slot: string;
  status: string;
  summary: string;
  price: number;
}
export interface Dashboard {
  visits: Visit[];
  insights?: {
    visitors: number;
    matched: number;
    booked: number;
    arrived: number;
    preferences: { focus: string; n: number }[];
    modes: { mode: string; n: number }[];
  };
  stats: { n?: number; tokens?: number; latency?: number };
}
export interface EvalRow {
  text: string;
  expected: string;
  actual: string;
  ok: boolean;
  ms: number;
  tokens: number;
  mode: string;
}
export const money = (v: number) => "¥" + v.toLocaleString("zh-CN");
