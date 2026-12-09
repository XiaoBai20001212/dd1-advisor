import { ChartIcon } from './Icons';
import { formatGold, formatNumber } from '../format';
import type { HistoryPoint } from '../types';

interface HistoryTrendPanelProps {
  summary: string;
  history: HistoryPoint[];
}

export function HistoryTrendPanel({ summary, history }: HistoryTrendPanelProps) {
  const points = [...history].sort((a, b) => a.week - b.week);
  const maxStress = points.reduce((max, p) => Math.max(max, p.avg_stress), 0);
  const dynamicStressYMax = Math.max(100, Math.ceil(maxStress / 20) * 20);

  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title">
          <ChartIcon size={16} />
          <span>看过去 · 历周金币与全队压力走势</span>
        </h2>
        <span className="badge num">已记录 {points.length} 周快照</span>
      </div>

      <div className="panel-body">
        {summary && <div className="trend-summary-box">{summary}</div>}

        {points.length === 0 ? (
          <p className="score-detail">
            尚无历周历史记录，推进游戏周数后将自动按周归档趋势快照。
          </p>
        ) : (
          <>
            <div className="chart-grid">
              <MetricLineChart
                title="历周金币走势"
                points={points.map((p) => ({ week: p.week, value: p.gold }))}
                strokeColor="var(--primary)"
                formatValue={(v) => formatGold(v)}
                yMin={0}
              />
              <MetricLineChart
                title="全队平均压力（200 制）"
                points={points.map((p) => ({ week: p.week, value: p.avg_stress }))}
                strokeColor="var(--danger)"
                formatValue={(v) => `${v.toFixed(1)} / 200`}
                yMin={0}
                yFixedMax={dynamicStressYMax}
                referenceLine={{ value: 100, label: '100 折磨' }}
              />
            </div>

            <HistoryDataTable points={points} />
          </>
        )}
      </div>
    </section>
  );
}

function MetricLineChart({
  title, points, strokeColor, formatValue, yMin, yFixedMax, referenceLine,
}: {
  title: string;
  points: { week: number; value: number }[];
  strokeColor: string;
  formatValue: (v: number) => string;
  yMin: number;
  yFixedMax?: number;
  referenceLine?: { value: number; label: string };
}) {
  const width = 420;
  const height = 148;
  const padLeft = 48;
  const padRight = 24;
  const padY = 20;
  const plotW = width - padLeft - padRight;
  const plotH = height - padY * 2;

  const rawMax = Math.max(...points.map((p) => p.value), 1);
  const yMax = Math.max(yMin + 1, yFixedMax ?? Math.ceil(rawMax * 1.15));
  const spanY = Math.max(1, yMax - yMin);

  const coords = points.map((p, idx) => {
    const x = points.length === 1 ? padLeft + plotW / 2 : padLeft + (idx / (points.length - 1)) * plotW;
    const clamped = Math.max(yMin, Math.min(yMax, p.value));
    const y = padY + plotH - ((clamped - yMin) / spanY) * plotH;
    return { ...p, x, y };
  });

  const polyline = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
  const latest = points[points.length - 1];
  const refY =
    referenceLine && referenceLine.value >= yMin && referenceLine.value <= yMax
      ? padY + plotH - ((referenceLine.value - yMin) / spanY) * plotH
      : null;

  return (
    <figure className="chart-box" style={{ margin: 0 }}>
      <figcaption className="chart-caption">
        <span>{title}</span>
        <strong className="num" style={{ color: strokeColor }}>
          第 {latest.week} 周：{formatValue(latest.value)}
        </strong>
      </figcaption>

      <svg
        className="chart-svg"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${title}折线图，最新为第 ${latest.week} 周 ${formatValue(latest.value)}`}
      >
        {[0, 0.5, 1].map((frac) => {
          const y = padY + plotH * (1 - frac);
          const tickVal = Math.round(yMin + spanY * frac);
          const tickLabel = tickVal >= 1000 ? `${(tickVal / 1000).toFixed(1)}k` : String(tickVal);
          return (
            <g key={frac}>
              <text x={padLeft - 6} y={y + 4} textAnchor="end" fill="var(--ink-muted)" fontSize="12">
                {tickLabel}
              </text>
              <line
                x1={padLeft} y1={y} x2={width - padRight} y2={y}
                stroke="var(--border-subtle)" strokeDasharray={frac === 0 ? undefined : '3 3'}
              />
            </g>
          );
        })}

        {refY !== null && referenceLine && (
          <g>
            <line
              x1={padLeft} y1={refY} x2={width - padRight} y2={refY}
              stroke="var(--warn)" strokeOpacity="0.75" strokeDasharray="4 3"
            />
            <text x={width - padRight} y={Math.max(13, refY - 4)} textAnchor="end" fill="var(--warn)" fontSize="12">
              {referenceLine.label}
            </text>
          </g>
        )}

        {coords.length > 1 && (
          <polyline
            fill="none" stroke={strokeColor} strokeWidth="2.2"
            strokeLinejoin="round" strokeLinecap="round" points={polyline}
          />
        )}

        {coords.map((c) => (
          <g key={c.week}>
            <circle cx={c.x} cy={c.y} r="4.5" fill="var(--bg-surface)" stroke={strokeColor} strokeWidth="2.2" />
            <text x={c.x} y={height - 3} textAnchor="middle" fill="var(--ink-muted)" fontSize="12">
              W{c.week}
            </text>
          </g>
        ))}
      </svg>
    </figure>
  );
}

function HistoryDataTable({ points }: { points: HistoryPoint[] }) {
  const recent = [...points].reverse().slice(0, 12);

  return (
    <details className="fold-details">
      <summary>展开历周数值明细（近 {recent.length} 周）</summary>
      <div className="table-wrapper" style={{ marginBlockStart: '0.55rem' }} tabIndex={0} role="region" aria-label="历周历史数值明细表">
        <table className="supply-table num">
          <thead>
            <tr>
              <th scope="col">周数</th>
              <th scope="col" className="col-num">金币</th>
              <th scope="col" className="col-num">名册人数</th>
              <th scope="col" className="col-num">平均压力</th>
              <th scope="col" className="col-num">阵亡</th>
              <th scope="col">传家宝（雕 / 画 / 契 / 纹）</th>
            </tr>
          </thead>
          <tbody>
            {recent.map((p) => (
              <tr key={p.week}>
                <td>第 {p.week} 周</td>
                <td className="col-num">{formatNumber(p.gold)}</td>
                <td className="col-num">{p.roster_count}</td>
                <td className="col-num">{p.avg_stress.toFixed(1)}</td>
                <td className="col-num">{p.deaths}</td>
                <td>
                  {p.heirlooms.bust ?? 0} / {p.heirlooms.portrait ?? 0} /{' '}
                  {p.heirlooms.deed ?? 0} / {p.heirlooms.crest ?? 0}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
