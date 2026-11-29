import type { TrafficPoint, Granularity } from './index';

export interface AnalysisWindow {
  from: string;
  to: string;
}

export interface AiDevice {
  mac: string;
  hostname: string | null;
  ip: string | null;
}

interface CardBase {
  schema_version: 1;
  card_id: string;
  source_tool_call_id: string;
  title: string;
  window: AnalysisWindow;
}

export interface RankingCard extends CardBase {
  type: 'device_ranking';
  metric: 'total' | 'rx' | 'tx';
  items: (AiDevice & { rx_bytes: number; tx_bytes: number; share_percent: number })[];
}

export interface ProtocolCard extends CardBase {
  type: 'protocol_distribution';
  device: AiDevice;
  items: { layer7: string; rx_bytes: number; tx_bytes: number }[];
}

interface Coverage {
  successful_samples: number;
  expected_samples: number;
  sufficient: boolean;
}

export interface ComparisonCard extends CardBase {
  type: 'traffic_comparison';
  device: AiDevice | null;
  previous_window: AnalysisWindow;
  granularity: Granularity;
  current: TrafficPoint[];
  previous: TrafficPoint[];
  current_coverage: Coverage;
  previous_coverage: Coverage;
  rx_growth_percent: number | null;
  tx_growth_percent: number | null;
}

export type TrafficCard = RankingCard | ProtocolCard | ComparisonCard;

export interface ToolStatus {
  call_id: string;
  tool: string;
  label: string;
  state: 'running' | 'completed' | 'failed' | 'cancelled';
  detail?: string;
}

export type ChatEvent =
  | { event: 'status'; data: ToolStatus }
  | { event: 'message'; data: { delta: string } }
  | { event: 'card'; data: TrafficCard }
  | { event: 'error'; data: { code: string; message: string } }
  | { event: 'done'; data: { reason: 'completed' | 'error'; message_id: string } };

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  tools: ToolStatus[];
  cards: TrafficCard[];
  state: 'streaming' | 'completed' | 'failed' | 'cancelled';
  error?: string;
}
