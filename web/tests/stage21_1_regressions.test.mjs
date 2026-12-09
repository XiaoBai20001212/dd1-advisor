import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

let vite;
let formatMod;
let formatLabelsMod;
let apiMod;
let advisorDataMod;
let scorePanelMod;
let alertBannersMod;

before(async () => {
  vite = await createServer({
    root: new URL('..', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'),
    logLevel: 'silent',
    server: { middlewareMode: true },
    appType: 'custom',
  });
  formatMod = await vite.ssrLoadModule('/src/format.ts');
  formatLabelsMod = await vite.ssrLoadModule('/src/formatLabels.ts');
  apiMod = await vite.ssrLoadModule('/src/api.ts');
  advisorDataMod = await vite.ssrLoadModule('/src/hooks/useAdvisorData.ts');
  scorePanelMod = await vite.ssrLoadModule('/src/components/ScoreBreakdownPanel.tsx');
  alertBannersMod = await vite.ssrLoadModule('/src/components/AlertBanners.tsx');
});

after(async () => {
  if (vite) {
    await vite.close();
  }
});

describe('R2-01: heroStatusInfo 休整建筑名展示', () => {
  it('staffed 状态在 meta.status_zh 非空时仍拼接 building_name_zh', () => {
    const info = formatMod.heroStatusInfo('staffed', 'abbey', null, {
      stress_tone: 'danger',
      status_zh: '休整中',
      building_name_zh: '教堂',
      expected_buildings: ['abbey', 'tavern'],
    });
    assert.deepEqual(info, { label: '休整中 · 教堂', tone: 'warn' });
  });

  it('meta.status_zh 已包含建筑名时不重复拼接', () => {
    const info = formatMod.heroStatusInfo('staffed', 'tavern', null, {
      stress_tone: 'warn',
      status_zh: '休整中 · 酒馆',
      building_name_zh: '酒馆',
      expected_buildings: ['abbey', 'tavern'],
    });
    assert.deepEqual(info, { label: '休整中 · 酒馆', tone: 'warn' });
  });

  it('无 meta 时按 labels/兜底译名拼接建筑名，无建筑名时安全回退', () => {
    const withLabels = formatMod.heroStatusInfo('staffed', 'sanitarium', {
      game_fingerprint: 'fp1',
      buildings: { sanitarium: '疗养院' },
      dungeons: {},
      heirlooms: {},
      heirloom_short: {},
      trinket_rarities: {},
      upgrade_trees: {},
      resistances: {},
      quest_types: {},
    });
    assert.deepEqual(withLabels, { label: '休整中 · 疗养院', tone: 'warn' });

    const metaNoBuilding = formatMod.heroStatusInfo('staffed', '', null, {
      stress_tone: 'warn',
      status_zh: '休整中',
      building_name_zh: null,
      expected_buildings: [],
    });
    assert.deepEqual(metaNoBuilding, { label: '休整中', tone: 'warn' });

    const bare = formatMod.heroStatusInfo('staffed', '', null, null);
    assert.deepEqual(bare, { label: '城镇休整', tone: 'warn' });
  });

  it('非 staffed 状态继续优先使用 meta.status_zh 并保持语气', () => {
    const avail = formatMod.heroStatusInfo('available', '', null, {
      stress_tone: 'safe',
      status_zh: '可出征',
      expected_buildings: [],
    });
    assert.deepEqual(avail, { label: '可出征', tone: 'safe' });

    const dead = formatMod.heroStatusInfo('dead', '', null, {
      stress_tone: 'safe',
      status_zh: '已阵亡',
      expected_buildings: [],
    });
    assert.deepEqual(dead, { label: '已阵亡', tone: 'danger' });
  });
});

describe('R1-04 & R6-02: isPlanFulfilledInBuilding 设施与分科校验', () => {
  it('StressRelief 在教堂/酒馆任意合法减压房间均判已落实，即使 expected_activity 不同', () => {
    const meta = {
      stress_tone: 'danger',
      status_zh: '休整中',
      expected_buildings: ['abbey', 'tavern'],
      expected_activity: 'bar',
    };
    assert.equal(formatLabelsMod.isPlanFulfilledInBuilding('stress_relief', 'tavern', meta, 'bar'), true);
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('stress_relief', 'tavern', meta, 'gambling'),
      true,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('stress_relief', 'abbey', meta, 'meditation'),
      true,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('stress_relief', 'sanitarium', meta, 'treatment'),
      false,
    );
  });

  it('后端收窄 expected_buildings 时仍尊重合法建筑集合', () => {
    const meta = {
      stress_tone: 'danger',
      status_zh: '休整中',
      expected_buildings: ['tavern'],
      expected_activity: 'bar',
    };
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('stress_relief', 'tavern', meta, 'brothel'),
      true,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('stress_relief', 'abbey', meta, 'prayer'),
      false,
    );
  });

  it('疗养院怪癖科/锁癖与治病科仍严格校验 expected_activity', () => {
    const quirkMeta = {
      stress_tone: 'safe',
      status_zh: '休整中',
      expected_buildings: ['sanitarium'],
      expected_activity: 'treatment',
    };
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding(
        'sanitarium_treatment',
        'sanitarium',
        quirkMeta,
        'treatment',
      ),
      true,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding(
        'sanitarium_treatment',
        'sanitarium',
        quirkMeta,
        'disease_treatment',
      ),
      false,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('sanitarium_treatment', 'sanitarium', quirkMeta, ''),
      true,
    );
    // 无 meta 时的兜底分科保护
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding(
        'sanitarium_disease',
        'sanitarium',
        null,
        'disease_treatment',
      ),
      true,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('sanitarium_disease', 'sanitarium', null, 'treatment'),
      false,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('lock_quirk', 'sanitarium', null, 'treatment'),
      true,
    );
    assert.equal(
      formatLabelsMod.isPlanFulfilledInBuilding('lock_quirk', 'sanitarium', null, 'disease_treatment'),
      false,
    );
  });
});

describe('R1-05 & R5-03: ScoreBreakdownPanel 与 AlertBanners 空值与高危防御', () => {
  it('缺失 physicsMetrics（旧版 v1 响应）时不抛异常并展示安全提示', () => {
    const html = renderToStaticMarkup(
      React.createElement(scorePanelMod.ScoreBreakdownPanel, {
        strategyRole: undefined,
        strategyLabelZh: undefined,
        riskLevel: undefined,
        physicsMetrics: undefined,
        bossChecks: undefined,
        unquantifiedNotes: undefined,
      }),
    );
    assert.match(html, /暂无 v2 路线物理指标/);
    assert.match(html, /综合推荐/);
    assert.match(html, /中风险/);
    assert.doesNotMatch(html, /NaN/);
  });

  it('残缺或含 NaN 的 physicsMetrics 不会白屏或输出 NaN', () => {
    const html = renderToStaticMarkup(
      React.createElement(scorePanelMod.ScoreBreakdownPanel, {
        strategyRole: 'steady_progress',
        strategyLabelZh: '稳健推进',
        riskLevel: 'low',
        physicsMetrics: {
          t1_suppression_pct: Number.NaN,
          affliction_risk_pct: undefined,
          deaths_door_risk_pct: -5,
          expected_net_cashflow: Number.POSITIVE_INFINITY,
          expected_gross_loot: undefined,
          expected_provision_cost: null,
          expected_repair_cost: Number.NaN,
          expected_deaths: undefined,
        },
        bossChecks: [],
        unquantifiedNotes: [],
      }),
    );
    assert.match(html, /首轮压制/);
    assert.match(html, /预计净赚/);
    assert.doesNotMatch(html, /NaN/);
  });

  it('正常 v2 physicsMetrics 渲染完整物理指标与火把标签', () => {
    const html = renderToStaticMarkup(
      React.createElement(scorePanelMod.ScoreBreakdownPanel, {
        strategyRole: 'high_reward_push',
        strategyLabelZh: '高回报搏杀',
        riskLevel: 'high',
        physicsMetrics: {
          t1_suppression_pct: 78,
          affliction_risk_pct: 12,
          deaths_door_risk_pct: 2,
          expected_net_cashflow: 4250,
          torch_strategy: 'radiant',
          expected_gross_loot: 6800,
          expected_provision_cost: 1650,
          expected_repair_cost: 900,
          expected_deaths: 0.02,
        },
        bossChecks: [],
        unquantifiedNotes: [],
      }),
    );
    assert.match(html, /满亮火把/);
    assert.match(html, /78%/);
    assert.match(html, /\+4,250 金/);
  });

  it('AlertBanners 正确将 danger 级 HERO_AFFLICTED 归入高危区且容忍畸形条目', () => {
    const html = renderToStaticMarkup(
      React.createElement(alertBannersMod.AlertBanners, {
        connectionError: null,
        initError: null,
        onRetry: () => {},
        townEvent: null,
        unknownFields: [],
        warnings: [
          null,
          'legacy string warning',
          {
            severity: 'danger',
            code: 'HERO_AFFLICTED',
            message: '昆切尔布斯处于折磨状态，须送教堂/酒馆休整',
          },
        ],
      }),
    );
    assert.match(html, /高危风险与异常提醒（1 项）/);
    assert.match(html, /昆切尔布斯处于折磨状态/);
  });
});

describe('R2-02, R3-02 & R4-04: /api/labels 缓存键、StrictMode 与错误重试', () => {
  it('fetchLabels 附带 ?fp= 参数，且仅在 bypassCache=true 时传 cache: no-cache', async () => {
    const originalFetch = globalThis.fetch;
    const calls = [];
    globalThis.fetch = async (url, init) => {
      calls.push({ url, init });
      return {
        ok: true,
        status: 200,
        json: async () => ({
          game_fingerprint: 'fp/2026',
          buildings: {},
          dungeons: {},
          heirlooms: {},
          heirloom_short: {},
          trinket_rarities: {},
          upgrade_trees: {},
          resistances: {},
          quest_types: {},
        }),
      };
    };

    try {
      await apiMod.fetchLabels({ gameFingerprint: 'fp/2026' });
      await apiMod.fetchLabels({ gameFingerprint: 'fp/2026', bypassCache: true });
      await apiMod.fetchLabels({});
    } finally {
      globalThis.fetch = originalFetch;
    }

    assert.equal(calls[0].url, '/api/labels?fp=fp%2F2026');
    assert.equal(calls[0].init.cache, undefined);
    assert.equal(calls[1].url, '/api/labels?fp=fp%2F2026');
    assert.equal(calls[1].init.cache, 'no-cache');
    assert.equal(calls[2].url, '/api/labels');
    assert.equal(calls[2].init.cache, undefined);
  });

  it('React 19 StrictMode 双重挂载（挂载 -> 清理中止 -> 重挂载）不会永久锁死', async () => {
    const state = { cachedFp: '', lastFp: '', bypassCache: false, autoRetryCount: 0 };
    const fetchCalls = [];
    const results = [];

    const mockFetch = ({ gameFingerprint, bypassCache, signal }) => {
      fetchCalls.push({ gameFingerprint, bypassCache, signal });
      return new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        queueMicrotask(() => {
          if (!signal.aborted) {
            resolve({ game_fingerprint: gameFingerprint });
          }
        });
      });
    };

    // 模拟 StrictMode 第 1 次挂载与立即清理中止
    const cleanup1 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_strict',
      state,
      fetchFn: mockFetch,
      onSuccess: (r) => results.push(r),
      onScheduleRetry: () => {},
    });
    assert.equal(typeof cleanup1, 'function');
    cleanup1();

    // 模拟 StrictMode 第 2 次重挂载
    const cleanup2 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_strict',
      state,
      fetchFn: mockFetch,
      onSuccess: (r) => results.push(r),
      onScheduleRetry: () => {},
    });
    await new Promise((r) => setTimeout(r, 20));
    cleanup2?.();

    assert.equal(fetchCalls.length, 2);
    assert.equal(results.length, 1);
    assert.equal(results[0].game_fingerprint, 'fp_strict');
    assert.equal(state.cachedFp, 'fp_strict');
  });

  it('非 503 瞬时错误自动退避重试，404 停止重试，断线恢复后可重新拉取', async () => {
    const state = { cachedFp: '', lastFp: '', bypassCache: false, autoRetryCount: 0 };
    let attempts = 0;
    let scheduled = 0;
    let resolved = null;

    const flakyFetch = async ({ gameFingerprint }) => {
      attempts += 1;
      if (attempts === 1) {
        throw new apiMod.ApiError(500, '瞬时服务端故障');
      }
      return { game_fingerprint: gameFingerprint };
    };

    const cleanup1 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_retry',
      state,
      fetchFn: flakyFetch,
      onSuccess: (r) => {
        resolved = r;
      },
      onScheduleRetry: () => {
        scheduled += 1;
      },
      retryBaseMs: 10,
    });
    await new Promise((r) => setTimeout(r, 35));
    cleanup1?.();

    assert.equal(attempts, 1);
    assert.equal(scheduled, 1);
    assert.equal(state.autoRetryCount, 1);
    assert.equal(state.cachedFp, '');

    // 第 2 次触发成功
    const cleanup2 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_retry',
      state,
      fetchFn: flakyFetch,
      onSuccess: (r) => {
        resolved = r;
      },
      onScheduleRetry: () => {
        scheduled += 1;
      },
      retryBaseMs: 10,
    });
    await new Promise((r) => setTimeout(r, 20));
    cleanup2?.();

    assert.equal(attempts, 2);
    assert.equal(resolved?.game_fingerprint, 'fp_retry');
    assert.equal(state.cachedFp, 'fp_retry');
    assert.equal(state.autoRetryCount, 0);

    // 404 不应触发自动重试风暴
    const state404 = { cachedFp: '', lastFp: '', bypassCache: false, autoRetryCount: 0 };
    let retry404 = 0;
    const cleanup404 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_404',
      state: state404,
      fetchFn: async () => {
        throw new apiMod.ApiError(404, 'Not Found');
      },
      onSuccess: () => {},
      onScheduleRetry: () => {
        retry404 += 1;
      },
      retryBaseMs: 10,
    });
    await new Promise((r) => setTimeout(r, 30));
    cleanup404?.();
    assert.equal(retry404, 0);

    // 耗尽重试后，断线（canFetch=false）复位计数，恢复在线可再次拉取
    const stateRecover = { cachedFp: '', lastFp: 'fp_rec', bypassCache: false, autoRetryCount: 3 };
    advisorDataMod.runLabelsFetchEffect({
      canFetch: false,
      gameFingerprint: 'fp_rec',
      state: stateRecover,
      fetchFn: async () => ({ game_fingerprint: 'fp_rec' }),
      onSuccess: () => {},
      onScheduleRetry: () => {},
    });
    assert.equal(stateRecover.autoRetryCount, 0);
  });

  it('重扫后 bypassCache 在 StrictMode 中止后不丢失，成功后才清零', async () => {
    const state = { cachedFp: '', lastFp: 'fp_same', bypassCache: true, autoRetryCount: 0 };
    const seenBypass = [];

    const mockFetch = ({ gameFingerprint, bypassCache, signal }) => {
      seenBypass.push(bypassCache);
      return new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
        queueMicrotask(() => {
          if (!signal.aborted) resolve({ game_fingerprint: gameFingerprint });
        });
      });
    };

    const cleanup1 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_same',
      state,
      fetchFn: mockFetch,
      onSuccess: () => {},
      onScheduleRetry: () => {},
    });
    cleanup1();
    assert.equal(state.bypassCache, true);

    const cleanup2 = advisorDataMod.runLabelsFetchEffect({
      canFetch: true,
      gameFingerprint: 'fp_same',
      state,
      fetchFn: mockFetch,
      onSuccess: () => {},
      onScheduleRetry: () => {},
    });
    await new Promise((r) => setTimeout(r, 20));
    cleanup2?.();

    assert.deepEqual(seenBypass, [true, true]);
    assert.equal(state.bypassCache, false);
    assert.equal(state.cachedFp, 'fp_same');
  });
});

describe('2.1-2P: gameModeLabel 模式别名对齐', () => {
  it('将 stygian 与 ngp 别名统一展示为冥暗模式', () => {
    assert.equal(formatMod.gameModeLabel('new_game_plus'), '冥暗模式');
    assert.equal(formatMod.gameModeLabel('stygian'), '冥暗模式');
    assert.equal(formatMod.gameModeLabel('Stygian'), '冥暗模式');
    assert.equal(formatMod.gameModeLabel('ngp'), '冥暗模式');
    assert.equal(formatMod.gameModeLabel('NGP'), '冥暗模式');
    assert.equal(formatMod.gameModeLabel('bloodmoon'), '血月模式');
    assert.equal(formatMod.gameModeLabel('radiant'), '光照模式');
    assert.equal(formatMod.gameModeLabel('base'), '标准模式');
  });
});
