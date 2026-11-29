<template>
  <div class="AiChartCard">
    <header class="card-heading">
      <div>
        <h3>{{ card.title }}</h3>
        <p v-if="card.type !== 'device_ranking'">
          {{ card.device?.hostname || card.device?.ip || card.device?.mac || 'WAN 接口' }}
        </p>
      </div>
      <div
        v-if="card.type === 'protocol_distribution'"
        class="metric-tabs"
        aria-label="协议流量统计方式"
      >
        <button
          v-for="item in metricOptions"
          :key="item.value"
          type="button"
          :class="{ selected: metric === item.value }"
          :aria-pressed="metric === item.value"
          @click="metric = item.value"
        >
          {{ item.label }}
        </button>
      </div>
      <span v-else class="chart-badge">{{
        card.type === 'device_ranking' ? rankingLabel : '历史对比'
      }}</span>
    </header>
    <p class="window-label">{{ card.window.from }} — {{ card.window.to }} · 北京时间</p>
    <p v-if="card.type === 'traffic_comparison'" class="window-label">
      对比：{{ card.previous_window.from }} — {{ card.previous_window.to }}
    </p>
    <div v-if="hasData" ref="chartEl" class="mini-chart" role="img" :aria-label="card.title"></div>
    <div v-else class="chart-empty">所选窗口没有可展示的数据</div>
    <div v-if="card.type === 'device_ranking'" class="device-links">
      <RouterLink v-for="device in card.items" :key="device.mac" :to="`/devices/${device.mac}`">
        {{ device.hostname || device.ip || device.mac }}
        <span>{{ device.share_percent.toFixed(1) }}%</span>
      </RouterLink>
    </div>
    <template v-if="card.type === 'traffic_comparison'">
      <div class="comparison-summary">
        <span
          >下行变化 <b>{{ growthLabel(card.rx_growth_percent) }}</b></span
        >
        <span
          >上行变化 <b>{{ growthLabel(card.tx_growth_percent) }}</b></span
        >
      </div>
      <p
        v-if="!card.current_coverage.sufficient || !card.previous_coverage.sufficient"
        class="coverage-note"
      >
        采集覆盖不足，无法确认历史增幅。当前 {{ card.current_coverage.successful_samples }}/{{
          card.current_coverage.expected_samples
        }}
        次， 历史 {{ card.previous_coverage.successful_samples }}/{{
          card.previous_coverage.expected_samples
        }}
        次。
      </p>
      <p class="window-label">纵轴为时间桶内字节量；历史曲线按相对时间对齐，缺失数据不补零。</p>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { RouterLink } from 'vue-router';
import * as echarts from 'echarts';
import type { TrafficCard, ComparisonCard } from '../../types/ai';
import { fmtBytes, fmtBytesShort, parseTs } from '../../utils/format';

const props = defineProps<{ card: TrafficCard }>();
const chartEl = ref<HTMLDivElement | null>(null);
const metric = ref<'total' | 'rx' | 'tx'>('total');
const metricOptions = [
  { value: 'total' as const, label: '总量' },
  { value: 'rx' as const, label: '下行' },
  { value: 'tx' as const, label: '上行' },
];
const rankingLabel = computed(() =>
  props.card.type === 'device_ranking'
    ? { total: '总流量排名', rx: '下载排名', tx: '上传排名' }[props.card.metric]
    : ''
);
const hasData = computed(() =>
  props.card.type === 'traffic_comparison'
    ? props.card.current.length > 0 || props.card.previous.length > 0
    : props.card.type === 'protocol_distribution'
      ? props.card.items.some((item) =>
          metric.value === 'total'
            ? item.rx_bytes + item.tx_bytes > 0
            : item[`${metric.value}_bytes`] > 0
        )
      : props.card.items.length > 0
);
let chart: echarts.ECharts | null = null;
let observer: ResizeObserver | null = null;

/**
 * @description: 空历史基数或覆盖不足时不显示虚假的增长率
 */
function growthLabel(value: number | null): string {
  return value === null
    ? '无法比较'
    : `${value > 0 ? '↑ ' : value < 0 ? '↓ ' : ''}${Math.abs(value).toFixed(1)}%`;
}

/**
 * @description: 按当前窗口对齐历史时间，保留空洞，禁止把缺失记录当零
 */
function comparisonOption(card: ComparisonCard): echarts.EChartsOption {
  const OFFSET = parseTs(card.window.from).getTime() - parseTs(card.previous_window.from).getTime();
  const current = new Map(card.current.map((point) => [parseTs(point.ts).getTime(), point]));
  const previous = new Map(
    card.previous.map((point) => [parseTs(point.ts).getTime() + OFFSET, point])
  );
  const timestamps = [...new Set([...current.keys(), ...previous.keys()])].sort(
    (left, right) => left - right
  );
  return {
    tooltip: {
      trigger: 'axis',
      renderMode: 'richText',
      valueFormatter: (value) =>
        value === null || value === undefined ? '缺失' : fmtBytes(Number(value)),
    },
    legend: { top: 0, textStyle: { fontSize: 11 } },
    grid: { top: 54, left: 12, right: 16, bottom: 12, containLabel: true },
    xAxis: {
      type: 'category',
      data: timestamps.map((time) => {
        const date = new Date(time);
        return card.granularity === 'day'
          ? `${date.getMonth() + 1}/${date.getDate()}`
          : `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
      }),
    },
    yAxis: { type: 'value', axisLabel: { formatter: fmtBytesShort } },
    series: [
      { name: '当前下行', color: '#2563eb', values: current, field: 'rx_bytes', historical: false },
      { name: '当前上行', color: '#059669', values: current, field: 'tx_bytes', historical: false },
      { name: '历史下行', color: '#93b4f5', values: previous, field: 'rx_bytes', historical: true },
      { name: '历史上行', color: '#86cbb5', values: previous, field: 'tx_bytes', historical: true },
    ].map((item) => ({
      name: item.name,
      type: 'line',
      symbol: 'circle',
      symbolSize: 4,
      connectNulls: false,
      itemStyle: { color: item.color },
      lineStyle: { type: item.historical ? 'dashed' : 'solid', width: 2 },
      data: timestamps.map(
        (time) => item.values.get(time)?.[item.field as 'rx_bytes' | 'tx_bytes'] ?? null
      ),
    })),
  };
}

/**
 * @description: 按固定卡片类型生成 ECharts 配置，不执行模型生成的代码或 HTML
 */
function buildOption(): echarts.EChartsOption {
  const card = props.card;
  let option: echarts.EChartsOption;
  if (card.type === 'device_ranking') {
    option = {
      tooltip: {
        trigger: 'axis',
        renderMode: 'richText',
        axisPointer: { type: 'shadow' },
        valueFormatter: (value) => fmtBytes(Number(value)),
      },
      legend: { data: ['下行', '上行'], top: 0 },
      grid: { left: 8, right: 24, top: 38, bottom: 12, containLabel: true },
      xAxis: { type: 'value', axisLabel: { formatter: fmtBytesShort } },
      yAxis: {
        type: 'category',
        inverse: true,
        data: card.items.map((item) => item.hostname || item.ip || item.mac),
        axisLabel: { width: 110, overflow: 'truncate' },
      },
      series: [
        {
          name: '下行',
          type: 'bar',
          stack: 'traffic',
          itemStyle: { color: '#2563eb' },
          data: card.items.map((item) => item.rx_bytes),
        },
        {
          name: '上行',
          type: 'bar',
          stack: 'traffic',
          itemStyle: { color: '#059669' },
          data: card.items.map((item) => item.tx_bytes),
        },
      ],
    };
  } else if (card.type === 'protocol_distribution') {
    option = {
      tooltip: {
        trigger: 'item',
        renderMode: 'richText',
        valueFormatter: (value) => fmtBytes(Number(value)),
      },
      legend: { type: 'scroll', bottom: 0, textStyle: { fontSize: 11 } },
      series: [
        {
          type: 'pie',
          radius: ['42%', '68%'],
          center: ['50%', '44%'],
          stillShowZeroSum: false,
          label: { formatter: '{b}: {d}%', fontSize: 11 },
          data: card.items.map((item) => ({
            name: item.layer7 === '__other__' ? '其他' : item.layer7,
            value:
              metric.value === 'total'
                ? item.rx_bytes + item.tx_bytes
                : item[`${metric.value}_bytes`],
          })),
        },
      ],
    };
  } else {
    option = comparisonOption(card);
  }
  return option;
}

/**
 * @description: 在模板容器可用时创建图表，空态切换时释放实例
 */
function render(): void {
  if (chart && chart.getDom() !== chartEl.value) dispose();
  if (chartEl.value) {
    if (!chart) {
      chart = echarts.init(chartEl.value);
      observer = new ResizeObserver(() => chart?.resize());
      observer.observe(chartEl.value);
    }
    chart.setOption(buildOption(), true);
  }
}

/**
 * @description: 图表离开页面时同步释放尺寸监听和画布
 */
function dispose(): void {
  observer?.disconnect();
  observer = null;
  chart?.dispose();
  chart = null;
}

onMounted(render);
watch([() => props.card, metric], render, { flush: 'post' });
onBeforeUnmount(dispose);
</script>

<style scoped>
.AiChartCard {
  min-width: 0;
  padding: 18px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
}
.card-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.card-heading h3 {
  margin: 0;
  color: #1e293b;
  font-size: 14px;
}
.card-heading p {
  margin: 5px 0 0;
  color: #64748b;
  font-size: 12px;
}
.chart-badge {
  white-space: nowrap;
  color: #2563eb;
  background: #eff6ff;
  border-radius: 5px;
  padding: 4px 7px;
  font-size: 11px;
}
.window-label {
  margin: 9px 0;
  color: #64748b;
  font-size: 11px;
  line-height: 1.6;
}
.mini-chart {
  width: 100%;
  height: 270px;
}
.chart-empty {
  padding: 48px 8px;
  text-align: center;
  color: #94a3b8;
  font-size: 13px;
}
.metric-tabs {
  display: flex;
  background: #f1f5f9;
  border-radius: 6px;
  padding: 3px;
}
.metric-tabs button {
  padding: 4px 8px;
  border: 0;
  border-radius: 4px;
  cursor: pointer;
  color: #64748b;
  background: transparent;
  font-size: 11px;
}
.metric-tabs button.selected {
  color: #2563eb;
  background: #fff;
}
.device-links {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.device-links a {
  padding: 5px 8px;
  border-radius: 5px;
  color: #475569;
  background: #f8fafc;
  text-decoration: none;
  font-size: 11px;
}
.device-links span {
  margin-left: 6px;
  color: #2563eb;
}
.comparison-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  font-size: 12px;
  color: #64748b;
}
.comparison-summary b {
  margin-left: 6px;
  color: #334155;
}
.coverage-note {
  color: #b45309;
  font-size: 12px;
  line-height: 1.7;
}
@media (max-width: 600px) {
  .AiChartCard {
    padding: 12px;
  }
  .mini-chart {
    height: 240px;
  }
}
</style>
