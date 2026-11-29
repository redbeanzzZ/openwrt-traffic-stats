import { Router } from 'express';
import {
  AnalysisError,
  parseAnalysisWindow,
  queryDeviceProtocols,
  queryDiagnosisContext,
  queryTopDevices,
} from '../services/traffic-analysis.js';

const router = Router();

/** @description: 设备流量排名，排序及数量均使用白名单 */
router.get('/top-devices', async (req, res, next) => {
  try {
    const window = parseAnalysisWindow(req.query.from, req.query.to);
    const METRIC = req.query.metric ?? 'total';
    const LIMIT = Number(req.query.limit ?? 5);
    if (
      !['total', 'rx', 'tx'].includes(String(METRIC)) ||
      !Number.isInteger(LIMIT) ||
      LIMIT < 1 ||
      LIMIT > 10
    ) {
      throw new AnalysisError(400, 'metric 必须是 total/rx/tx，limit 必须为 1~10');
    }
    res.json(await queryTopDevices(window, METRIC as 'total' | 'rx' | 'tx', LIMIT));
  } catch (error) {
    if (error instanceof AnalysisError) res.status(error.status).json({ error: error.message });
    else next(error);
  }
});

/** @description: 查询 MAC 或当前 IP 对应的协议分布 */
router.get('/protocols', async (req, res, next) => {
  try {
    const window = parseAnalysisWindow(req.query.from, req.query.to);
    if (typeof req.query.device !== 'string') throw new AnalysisError(400, 'device 为必填参数');
    res.json(await queryDeviceProtocols(window, req.query.device));
  } catch (error) {
    if (error instanceof AnalysisError) res.status(error.status).json({ error: error.message });
    else next(error);
  }
});

/** @description: 查询同等时长的当前及历史窗口，并返回采集完整性证据 */
router.get('/context', async (req, res, next) => {
  try {
    const window = parseAnalysisWindow(req.query.from, req.query.to);
    const previousWindow = parseAnalysisWindow(req.query.previous_from, req.query.previous_to);
    if (
      Date.parse(window.to) - Date.parse(window.from) !==
      Date.parse(previousWindow.to) - Date.parse(previousWindow.from)
    ) {
      throw new AnalysisError(400, '对比窗口时长必须相同');
    }
    if (req.query.device !== undefined && typeof req.query.device !== 'string')
      throw new AnalysisError(400, 'device 必须是字符串');
    res.json(await queryDiagnosisContext(window, previousWindow, req.query.device));
  } catch (error) {
    if (error instanceof AnalysisError) res.status(error.status).json({ error: error.message });
    else next(error);
  }
});

export default router;
