import type { Needs, Product } from "../shared/types";

export const toolNames: Record<string, string> = {
  recommend: "查询商品和报价",
  compare: "对比参数",
  nearby: "查询其他门店",
  schedule: "查询时段",
  trade: "换新指引",
  policy: "查询政策",
};
export interface ChatCard {
  store: number;
  product: Product;
  reason: string;
}
export type BookingAction =
  { action: "create"; nick: string; consent: true } | { action: "cancel" };
interface Draft {
  s: number;
  name?: string;
  gb?: number;
  price?: number;
  slot?: string;
  booking?: boolean;
}
interface Visit extends Draft {
  id: string;
  status: string;
}
export interface ToolResult {
  alternatives?: {
    s: number;
    i: number;
    name: string;
    gb: number;
    price: number;
  }[];
  selecting?: boolean;
  draft?: Draft;
  visits?: Visit[];
  target?: Visit;
  tool: string;
  needs_handoff?: boolean;
  cards: ChatCard[];
  text: string;
  slots: string[];
  source: string;
  citation?: { body: string; url?: string | null } | null;
  retrieval?: string;
}
interface Step {
  name: string;
  ms: number;
  tokens?: number;
  mode?: string;
  tool?: string;
}
export interface Turn {
  id: string;
  question: string;
  results: ToolResult[];
  advice: string;
  needs: Needs;
  trace: Step[];
  mode: string;
  model?: string;
  tokens: number;
  ms: number;
}
export interface Thread {
  id: string;
  title: string;
  revision: number;
}
export interface Conversation extends Thread {
  pending_task?: boolean;
  turns: Turn[];
  handoffs: string[];
}
export type StreamEvent =
  | { kind: "status" | "delta" | "error"; data: string }
  | { kind: "plan"; data: { mode: string; tools: string[] } }
  | { kind: "results"; data: ToolResult[] }
  | { kind: "done"; data: Turn };

export async function streamTurn(
  path: string,
  body: { text: string; live: boolean; revision: number },
  signal: AbortSignal,
  onEvent: (event: StreamEvent) => void,
  onReady: (id: string) => void,
) {
  const response = await fetch("/api/" + path, {
    method: "POST",
    signal,
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(body),
  });
  if (!response.ok || !response.body) {
    const problem = await response.json().catch(() => null);
    throw new Error(
      typeof problem?.detail === "string"
        ? problem.detail
        : "无法开始对话，请重试",
    );
  }
  const runId = response.headers.get("X-Request-ID") ?? "";
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "",
    done = false;
  try {
    while (true) {
      const result = await reader.read();
      if (result.done) break;
      pending += result.value;
      let end = pending.indexOf("\n\n");
      while (end >= 0) {
        const frame = pending.slice(0, end);
        pending = pending.slice(end + 2);
        if (frame.startsWith("data: ")) {
          const event = JSON.parse(frame.slice(6)) as StreamEvent;
          if (event.kind === "error") throw new Error(event.data);
          if (event.kind === "done") done = true;
          if (event.kind === "status") onReady(runId);
          onEvent(event);
        }
        end = pending.indexOf("\n\n");
      }
    }
    if (!done) throw new Error("连接已中断，请重新打开对话确认进度");
  } finally {
    reader.releaseLock();
  }
}
