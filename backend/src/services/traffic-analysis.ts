import { isIP } from 'node:net';
import type { RowDataPacket } from 'mysql2';
import { pool } from '../db/pool.js';
import { config } from '../config/index.js';

export interface AnalysisWindow {
  from: string;
  to: string;
}

interface TrafficRow extends RowDataPacket {
  rx_bytes: string | number;
  tx_bytes: string | number;
}

interface DeviceRow extends RowDataPacket {
  mac: string;
  hostname: string | null;
  ip: string | null;
}

export class AnalysisError extends Error {
  constructor(
    public readonly status: number,
    message: string
  ) {
    super(message);
  }
}

/** @description: 校验北京时间窗口，限制单次查询最多 31 天，使用左闭右开区间 */
export function parseAnalysisWindow(from: unknown, to: unknown): AnalysisWindow {
  const FORMAT = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
  if (
    typeof from !== 'string' ||
    typeof to !== 'string' ||
    !FORMAT.test(from) ||
    !FORMAT.test(to)
  ) {
    throw new AnalysisError(400, 'from/to 必须是北京时间 YYYY-MM-DD HH:mm:ss');
  }
  const START = Date.parse(`${from.replace(' ', 'T')}+08:00`);
  const END = Date.parse(`${to.replace(' ', 'T')}+08:00`);
  if (!Number.isFinite(START) || !Number.isFinite(END))
    throw new AnalysisError(400, '查询日期无效');
  const normalized = [START, END].map((value) =>
    new Date(value + 8 * 3600_000).toISOString().slice(0, 19).replace('T', ' ')
  );
  if (normalized[0] !== from || normalized[1] !== to) {
    throw new AnalysisError(400, '查询日期无效');
  }
  if (END <= START || END - START > 31 * 86400_000) {
    throw new AnalysisError(400, '查询窗口必须大于零且不超过 31 天');
  }
  return { from, to };
}

/** @description: 通过稳定的 MAC 或当前 IP 定位设备，禁止猜测历史 IP 归属 */
export async function resolveAnalysisDevice(identifier: string): Promise<DeviceRow> {
  const IS_MAC = /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(identifier);
  if (!IS_MAC && !isIP(identifier)) throw new AnalysisError(400, '设备标识必须是 MAC 或 IP');
  const [rows] = await pool.query<DeviceRow[]>(
    `SELECT mac, hostname, ip_last AS ip FROM device_info WHERE ${IS_MAC ? 'mac' : 'ip_last'} = ? LIMIT 2`,
    [identifier.toLowerCase()]
  );
  if (!rows.length) throw new AnalysisError(404, '未找到该设备');
  if (rows.length > 1) throw new AnalysisError(409, '该 IP 对应多个设备，请使用 MAC 查询');
  return rows[0];
}

/** @description: 返回设备排名及全体设备流量，排名占比不以 Top N 小计为分母 */
export async function queryTopDevices(
  window: AnalysisWindow,
  metric: 'total' | 'rx' | 'tx',
  limit: number
) {
  const columns = {
    total: '(SUM(d.rx_bytes) + SUM(d.tx_bytes))',
    rx: 'SUM(d.rx_bytes)',
    tx: 'SUM(d.tx_bytes)',
  };
  const [[rows], [totals]] = await Promise.all([
    pool.query<(DeviceRow & TrafficRow)[]>(
      `SELECT d.mac, i.hostname, i.ip_last AS ip, SUM(d.rx_bytes) AS rx_bytes, SUM(d.tx_bytes) AS tx_bytes
         FROM device_traffic d LEFT JOIN device_info i ON i.mac = d.mac
        WHERE d.ts >= ? AND d.ts < ?
        GROUP BY d.mac, i.hostname, i.ip_last ORDER BY ${columns[metric]} DESC LIMIT ?`,
      [window.from, window.to, limit]
    ),
    pool.query<TrafficRow[]>(
      'SELECT COALESCE(SUM(rx_bytes), 0) AS rx_bytes, COALESCE(SUM(tx_bytes), 0) AS tx_bytes FROM device_traffic WHERE ts >= ? AND ts < ?',
      [window.from, window.to]
    ),
  ]);
  const total = { rx_bytes: Number(totals[0].rx_bytes), tx_bytes: Number(totals[0].tx_bytes) };
  const DENOMINATOR =
    metric === 'total' ? total.rx_bytes + total.tx_bytes : total[`${metric}_bytes`];
  return {
    window,
    metric,
    total,
    devices: rows.map((row) => {
      const RX = Number(row.rx_bytes);
      const TX = Number(row.tx_bytes);
      const VALUE = metric === 'total' ? RX + TX : metric === 'rx' ? RX : TX;
      return {
        mac: row.mac,
        hostname: row.hostname,
        ip: row.ip,
        rx_bytes: RX,
        tx_bytes: TX,
        share_percent: DENOMINATOR ? (VALUE / DENOMINATOR) * 100 : 0,
      };
    }),
  };
}

/** @description: 返回所选设备协议及独立的上传、下载占比 */
export async function queryDeviceProtocols(window: AnalysisWindow, identifier: string) {
  const device = await resolveAnalysisDevice(identifier);
  const [rows] = await pool.query<(TrafficRow & { layer7: string })[]>(
    `SELECT layer7, SUM(rx_bytes) AS rx_bytes, SUM(tx_bytes) AS tx_bytes FROM device_traffic
      WHERE mac = ? AND ts >= ? AND ts < ? GROUP BY layer7 ORDER BY (SUM(rx_bytes) + SUM(tx_bytes)) DESC`,
    [device.mac, window.from, window.to]
  );
  const items = rows.map((row) => ({
    layer7: row.layer7,
    rx_bytes: Number(row.rx_bytes),
    tx_bytes: Number(row.tx_bytes),
  }));
  const RX = items.reduce((sum, item) => sum + item.rx_bytes, 0);
  const TX = items.reduce((sum, item) => sum + item.tx_bytes, 0);
  return {
    window,
    device,
    protocols: items.map((item) => ({
      ...item,
      total_percent: RX + TX ? ((item.rx_bytes + item.tx_bytes) / (RX + TX)) * 100 : 0,
      rx_percent: RX ? (item.rx_bytes / RX) * 100 : 0,
      tx_percent: TX ? (item.tx_bytes / TX) * 100 : 0,
    })),
  };
}

/** @description: 查询有界时间序列，缺失时间桶保持缺失，由采集状态判断数据完整性 */
async function querySeries(
  window: AnalysisWindow,
  granularity: 'minute' | 'hour' | 'day',
  mac?: string
) {
  const formats = {
    minute: '%Y-%m-%d %H:%i:00',
    hour: '%Y-%m-%d %H:00:00',
    day: '%Y-%m-%d 00:00:00',
  };
  const [rows] = await pool.query<(TrafficRow & { ts: string })[]>(
    `SELECT DATE_FORMAT(ts, '${formats[granularity]}') AS ts, SUM(rx_bytes) AS rx_bytes, SUM(tx_bytes) AS tx_bytes
       FROM ${mac ? 'device_traffic' : 'iface_traffic'}
      WHERE ${mac ? 'mac' : 'iface'} = ? AND ts >= ? AND ts < ? GROUP BY 1 ORDER BY 1`,
    [mac ?? config.watchIfaces[0], window.from, window.to]
  );
  const points = rows.map((row) => ({
    ts: row.ts,
    rx_bytes: Number(row.rx_bytes),
    tx_bytes: Number(row.tx_bytes),
  }));
  const RX = points.reduce((sum, point) => sum + point.rx_bytes, 0);
  const TX = points.reduce((sum, point) => sum + point.tx_bytes, 0);
  const SECONDS =
    (Date.parse(`${window.to.replace(' ', 'T')}+08:00`) -
      Date.parse(`${window.from.replace(' ', 'T')}+08:00`)) /
    1000;
  return {
    points,
    rx_bytes: RX,
    tx_bytes: TX,
    avg_rx_mbps: (RX * 8) / SECONDS / 1_000_000,
    avg_tx_mbps: (TX * 8) / SECONDS / 1_000_000,
  };
}

/** @description: 用成功采集日志判断覆盖率，避免把设备空闲与采集失败混为一谈 */
async function queryCoverage(window: AnalysisWindow, job: 'nlbw' | 'iface') {
  const [[row]] = await pool.query<RowDataPacket[]>(
    "SELECT COUNT(*) AS samples FROM collector_log WHERE job = ? AND status = 'ok' AND ts >= ? AND ts < ?",
    [job, window.from, window.to]
  );
  const INTERVAL = job === 'nlbw' ? config.intervals.nlbw : config.intervals.iface;
  const SECONDS =
    (Date.parse(`${window.to.replace(' ', 'T')}+08:00`) -
      Date.parse(`${window.from.replace(' ', 'T')}+08:00`)) /
    1000;
  const EXPECTED = Math.max(1, Math.floor(SECONDS / INTERVAL));
  const SAMPLES = Number(row.samples);
  return {
    successful_samples: SAMPLES,
    expected_samples: EXPECTED,
    sufficient: SAMPLES >= EXPECTED * 0.8,
  };
}

/** @description: 合并设备、WAN、历史对比及采集证据，避免仅凭排名推断拥塞 */
export async function queryDiagnosisContext(
  window: AnalysisWindow,
  previousWindow: AnalysisWindow,
  identifier?: string
) {
  const device = identifier ? await resolveAnalysisDevice(identifier) : null;
  const SPAN =
    Date.parse(`${window.to.replace(' ', 'T')}+08:00`) -
    Date.parse(`${window.from.replace(' ', 'T')}+08:00`);
  const granularity = SPAN <= 2 * 3600_000 ? 'minute' : SPAN <= 3 * 86400_000 ? 'hour' : 'day';
  const [current, previous, wan, currentCoverage, previousCoverage, wanCoverage, [latest]] =
    await Promise.all([
      querySeries(window, granularity, device?.mac),
      querySeries(previousWindow, granularity, device?.mac),
      querySeries(window, granularity),
      queryCoverage(window, device ? 'nlbw' : 'iface'),
      queryCoverage(previousWindow, device ? 'nlbw' : 'iface'),
      queryCoverage(window, 'iface'),
      pool.query<RowDataPacket[]>(
        "SELECT job, MAX(ts) AS last_success_at FROM collector_log WHERE job IN ('nlbw', 'iface') AND status = 'ok' GROUP BY job"
      ),
    ]);
  const COMPARABLE = currentCoverage.sufficient && previousCoverage.sufficient;
  return {
    window,
    previous_window: previousWindow,
    device,
    granularity,
    current,
    previous,
    wan,
    growth: {
      rx_percent:
        COMPARABLE && previous.rx_bytes > 0
          ? (current.rx_bytes / previous.rx_bytes - 1) * 100
          : null,
      tx_percent:
        COMPARABLE && previous.tx_bytes > 0
          ? (current.tx_bytes / previous.tx_bytes - 1) * 100
          : null,
    },
    coverage: { current: currentCoverage, previous: previousCoverage, wan: wanCoverage },
    collection: {
      device_interval_sec: config.intervals.nlbw,
      iface_interval_sec: config.intervals.iface,
      latest,
    },
    iface: config.watchIfaces[0],
  };
}
