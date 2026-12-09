import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { after, before, describe, it } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const WEB_ROOT = path.resolve(new URL('..', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'));
const REPO_ROOT = path.resolve(WEB_ROOT, '..');
const STYLES_ROOT = path.join(WEB_ROOT, 'src', 'styles');
const GAMEDATA_CALC_PATH = path.join(REPO_ROOT, 'data', 'gamedata_calc.json');

let vite;
let realGamedata;
let formatLabelsMod;
let whatIfHelpersMod;
let whatIfBarMod;
let checklistPanelMod;
let topBarMod;
let planningTabMod;
let userPrefsMod;

before(async () => {
  realGamedata = JSON.parse(fs.readFileSync(GAMEDATA_CALC_PATH, 'utf8'));
  vite = await createServer({
    root: WEB_ROOT,
    logLevel: 'silent',
    server: { middlewareMode: true },
    appType: 'custom',
  });
  formatLabelsMod = await vite.ssrLoadModule('/src/formatLabels.ts');
  whatIfHelpersMod = await vite.ssrLoadModule('/src/hooks/whatIfHelpers.ts');
  whatIfBarMod = await vite.ssrLoadModule('/src/components/WhatIfBar.tsx');
  checklistPanelMod = await vite.ssrLoadModule('/src/components/ChecklistPanel.tsx');
  topBarMod = await vite.ssrLoadModule('/src/components/TopBar.tsx');
  planningTabMod = await vite.ssrLoadModule('/src/components/PlanningTab.tsx');
  userPrefsMod = await vite.ssrLoadModule('/src/hooks/useUserPrefs.ts');
});

after(async () => {
  if (vite) await vite.close();
});

describe('Phase 4 R2-01 & R2-02: 字号基准、热区与无 opacity 对比度静态护栏', () => {
  it('tokens.css 移除 html 14px 覆盖，定义双主题 --ink-on-safe，且全 CSS 无低于 0.75rem 的字号', () => {
    const tokensCss = fs.readFileSync(path.join(STYLES_ROOT, 'tokens.css'), 'utf8');
    const htmlBlock = tokensCss.match(/html\s*\{[^}]*\}/)?.[0] ?? '';
    assert.doesNotMatch(htmlBlock, /font-size\s*:\s*14px/i, 'html 不应硬编码 14px 压缩 rem 基准');
    assert.match(tokensCss, /--ink-on-safe:\s*#fdfcfa/i);
    assert.match(tokensCss, /--ink-on-safe:\s*#13211a/i);
    assert.match(tokensCss, /--ink-on-safe:\s*light-dark\(#fdfcfa,\s*#13211a\)/i);

    const cssFiles = fs.readdirSync(STYLES_ROOT).filter((f) => f.endsWith('.css')).sort();
    const tiny = [];
    for (const file of cssFiles) {
      const text = fs.readFileSync(path.join(STYLES_ROOT, file), 'utf8');
      for (const m of text.matchAll(/font-size\s*:\s*([0-9.]+)rem/gi)) {
        const val = Number(m[1]);
        if (val < 0.75) tiny.push(`${file}: ${val}rem`);
      }
    }
    assert.deepEqual(tiny, [], `存在低于 0.75rem (12px) 的字号: ${tiny.join(', ')}`);
  });

  it('微按钮具备 24×24px 最小点击热区，已完成/锁定/非存活项移除整卡 opacity 并使用 --ink-on-safe', () => {
    const checklistCss = fs.readFileSync(path.join(STYLES_ROOT, 'checklist.css'), 'utf8');
    const expeditionCss = fs.readFileSync(path.join(STYLES_ROOT, 'expedition.css'), 'utf8');
    const hamletCss = fs.readFileSync(path.join(STYLES_ROOT, 'hamlet.css'), 'utf8');
    const whatifCss = fs.readFileSync(path.join(STYLES_ROOT, 'whatif.css'), 'utf8');

    assert.match(checklistCss, /\.checklist-item\.is-done\s+\.check-mark\s*\{[^}]*color:\s*var\(--ink-on-safe\)/);
    assert.doesNotMatch(checklistCss, /\.checklist-item\.is-done\s*\{[^}]*opacity\s*:/);
    assert.doesNotMatch(hamletCss, /\.building-row\.is-locked\s*\{[^}]*opacity\s*:/);
    assert.doesNotMatch(hamletCss, /\.is-non-living[^{]*\{[^}]*opacity\s*:/);

    for (const [name, css, sel] of [
      ['check-ban-btn', checklistCss, /\.check-ban-btn\s*\{[^}]*\}/],
      ['slot-micro-btn', expeditionCss, /\.slot-micro-btn\s*\{[^}]*\}/],
      ['keep-hero-btn', hamletCss, /\.keep-hero-btn\s*\{[^}]*\}/],
      ['whatif-chip-remove', whatifCss, /\.whatif-chip-remove\s*\{[^}]*\}/],
    ]) {
      const block = css.match(sel)?.[0] ?? '';
      assert.match(block, /min-block-size\s*:\s*24px/, `${name} 缺少 min-block-size: 24px`);
      assert.match(block, /min-inline-size\s*:\s*24px/, `${name} 缺少 min-inline-size: 24px`);
    }
  });
});

describe('Phase 4 R2-03, R2-04, R2-06, R3-06, R3-07, R3-08: 关键组件文案、契约与交互渲染', () => {
  it('TopBar 渲染可见中文短标签「重算」「重扫」「简报」且 PlanningTab 文案一致', () => {
    const topHtml = renderToStaticMarkup(
      React.createElement(topBarMod.TopBar, {
        data: null,
        status: null,
        labels: null,
        activeTab: 'expedition',
        onSelectTab: () => {},
        connectionState: 'online',
        mutatingAction: null,
        isCopyingBrief: false,
        activeRiskMode: 'balanced',
        isRiskPreviewing: false,
        skipTownSpending: false,
        theme: 'light',
        onToggleTheme: () => {},
        onChangeRisk: () => {},
        onEmbarkAsIs: () => {},
        onReplan: () => {},
        onRescan: () => {},
        onCopyBrief: () => {},
      }),
    );
    assert.match(topHtml, />重算</);
    assert.match(topHtml, />重扫</);
    assert.match(topHtml, />简报</);

    const planHtml = renderToStaticMarkup(
      React.createElement(planningTabMod.PlanningTab, {
        data: {
          schema_version: 2, week: 3, risk_mode: 'balanced', locked_at: '', last_synced_at: '',
          save_fingerprint: 'fp3', recalculated: false, sync_reason: '', warnings: [],
          snapshot: {
            estate_name: '测试', game_mode: 'base', week: 3, in_raid: false,
            total_quests_finished: 2, enabled_dlcs: [], installed_dlcs: [],
            wallet: { gold: 8000, bust: 1, portrait: 1, deed: 1, crest: 5 },
            dungeon_levels: {}, buildings: [], roster: [], stage_coach_recruits: [],
            trinket_storage: [], nomad_wagon_trinkets: [], quests: [], town_event: null, unknown_fields: [],
          },
          snapshot_summary: {
            estate_name: '测试', game_mode: 'base', week: 3, in_raid: false,
            total_quests_finished: 2, wallet: { gold: 8000, bust: 1, portrait: 1, deed: 1, crest: 5 },
            roster_count: 4, avg_stress: 10, unlocked_buildings: [], checklist_completed: 0, checklist_total: 0,
          },
          plan: {
            schema_version: 2, week: 3, plan_id: 'p3', generated_at: '',
            budget_summary: { starting_gold: 8000, planned_spend: 0, remaining_gold: 8000, breakdown: { skills_gear: 0, sanitarium_stress: 0, nomad_trinkets: 0, provisions: 0 } },
            checklist: [], quest_recommendations: [], warnings: [],
            hamlet_advice: {
              recruits: [], hero_management: [], building_priorities: [], horizon_warnings: [],
              past_trend_summary: '',
              endgame_roster_tracker: { target_lv6_count: 16, current_lv5_plus: 0, role_gaps: [] },
            },
          },
        },
        history: [],
        brief: null,
        isCopyingBrief: false,
        onRefreshBrief: () => {},
        onCopyBrief: () => {},
      }),
    );
    assert.match(planHtml, /右上角「简报」/);
  });

  it('ChecklistPanel 保护 (Lv 0 -> 1) 不断行，并在锁定自定义条件时展示恢复默认入口', () => {
    const html = renderToStaticMarkup(
      React.createElement(checklistPanelMod.ChecklistPanel, {
        checklist: [
          {
            id: 'c1', action_id: 'building_upgrade:stage_coach.numrecruits:1', category: 'building',
            priority: 1, title: '升级驿站马车：驿站马车网络 (Lv 0 -> 1)', reason: '扩容马车',
            cost_gold: 0, cost_heirlooms: { deed: 3, crest: 4 },
            matcher: { kind: 'building_upgrade', building: 'stage_coach', tree: 'numrecruits', min_level: 1 },
            completed: false,
          },
        ],
        budgetSummary: {
          starting_gold: 11065, planned_spend: 2400, remaining_gold: 8665,
          breakdown: { skills_gear: 0, sanitarium_stress: 0, nomad_trinkets: 0, provisions: 2400 },
        },
        liveGold: 11065,
        lockedAt: '2026-12-09T10:00:00Z',
        provisionTier: 'steady',
        activeRouteLabel: '#1 遗迹短本',
        activeRiskMode: 'balanced',
        isPreviewActive: false,
        isSimulating: false,
        skipTownSpending: false,
        delta: null,
        bannedActions: [],
        lockedConstraintsSummary: '单路线（遗迹短本） · 保留 1 人',
        onClearLockedConstraints: () => {},
        onToggleBanAction: () => {},
      }),
    );
    assert.match(html, /class="check-nowrap">\(Lv 0 -&gt; 1\)<\/span>/);
    assert.match(html, /已锁定自定义条件：单路线（遗迹短本） · 保留 1 人/);
    assert.match(html, />恢复默认</);
  });

  it('WhatIfBar 拆分展示预计支出/预计结余绝对值+差值、支持解锁基线芯片、锁定中禁用×且地牢中显式提示', () => {
    const trinketId = Object.keys(realGamedata.trinkets)[0];
    const baseData = {
      schema_version: 2, week: 3, risk_mode: 'balanced', locked_at: '', last_synced_at: '',
      save_fingerprint: 'fp3', recalculated: false, sync_reason: '', warnings: [],
      snapshot: {
        estate_name: '测试', game_mode: 'base', week: 3, in_raid: false,
        total_quests_finished: 2, enabled_dlcs: [], installed_dlcs: [],
        wallet: { gold: 11065, bust: 1, portrait: 1, deed: 1, crest: 5 },
        dungeon_levels: {}, buildings: [],
        roster: [{ guid: 101, name: '雷纳德' }],
        stage_coach_recruits: [], trinket_storage: [],
        nomad_wagon_trinkets: [{ id: trinketId, name_zh: '太阳戒指', rarity: 'very_rare', price: 7500 }],
        quests: [{ index: 0, id: 'q0', dungeon: 'crypts', dungeon_name_zh: '遗迹', length: 1 }],
        town_event: null, unknown_fields: [],
      },
      snapshot_summary: {},
      plan: {
        schema_version: 2, week: 3, plan_id: 'p3', generated_at: '',
        budget_summary: { starting_gold: 11065, planned_spend: 4650, remaining_gold: 6415, breakdown: { skills_gear: 0, sanitarium_stress: 0, nomad_trinkets: 0, provisions: 2400 }, deferred_or_skipped: [] },
        checklist: [], quest_recommendations: [], hamlet_advice: { nomad_trinket_advice: [] }, warnings: [],
      },
    };
    const lookups = whatIfHelpersMod.buildWhatIfLookups(baseData, baseData, null, null);
    assert.equal(lookups.currentActionTitles.get(`nomad_trinket:${trinketId}`), '购入 太阳戒指');

    const baseConstraints = {
      ...whatIfHelpersMod.createEmptyConstraints(),
      torch_strategy: 'dim',
      keep_heroes: [101],
    };
    const draftConstraints = {
      ...whatIfHelpersMod.createEmptyConstraints(),
      torch_strategy: null,
      keep_heroes: [],
      pin_actions: [`nomad_trinket:${trinketId}`],
    };
    const html = renderToStaticMarkup(
      React.createElement(whatIfBarMod.WhatIfBar, {
        isPreviewActive: true,
        isSimulating: false,
        isCommitting: true,
        inRaid: true,
        simError: null,
        delta: {
          t1_suppression_base: 23, t1_suppression_sim: 23, t1_suppression_delta: 0,
          affliction_risk_base: 85, affliction_risk_sim: 85, affliction_risk_delta: 0,
          deaths_door_risk_base: 34, deaths_door_risk_sim: 34, deaths_door_risk_delta: 0,
          expected_net_cashflow_base: 797, expected_net_cashflow_sim: 797, expected_net_cashflow_delta: 0,
          planned_spend_base: 4650, planned_spend_sim: 2400, planned_spend_delta: -2250,
          remaining_gold_base: 6415, remaining_gold_sim: 8665, remaining_gold_delta: 2250,
          party_added_guids: [], party_removed_guids: [], crowded_out_actions: [], added_actions: [],
          town_actions_unchanged: false, summary_zh: '总支出减少', zero_reserve_warning_zh: null,
        },
        baseRiskMode: 'balanced',
        activeRiskMode: 'balanced',
        baseConstraints,
        constraints: draftConstraints,
        heroNames: lookups.heroNames,
        actionTitles: lookups.currentActionTitles,
        questTitles: lookups.questTitles,
        onCommit: () => {}, onReset: () => {}, onClearRisk: () => {}, onClearRoute: () => {},
        onClearSkipTown: () => {}, onClearTorch: () => {}, onRestoreTorch: () => {}, onClearReserve: () => {},
        onTogglePinHero: () => {}, onToggleBanHero: () => {}, onToggleKeepHero: () => {},
        onTogglePinAction: () => {}, onToggleBanAction: () => {},
      }),
    );
    assert.match(html, /预计支出<\/span><strong>2,400 金<\/strong><span[^>]*>\(-2,250 金\)/);
    assert.match(html, /预计结余<\/span><strong>8,665 金<\/strong><span[^>]*>\(\+2,250 金\)/);
    assert.match(html, /必做：购入 太阳戒指/);
    assert.doesNotMatch(html, new RegExp(`nomad_trinket:${trinketId}`));
    assert.match(html, /火把：恢复满亮/);
    assert.match(html, /取消保留：雷纳德/);
    assert.match(html, /class="whatif-chip-remove" disabled=""/);

    const raidHtml = renderToStaticMarkup(
      React.createElement(whatIfBarMod.WhatIfBar, {
        isPreviewActive: true, isSimulating: false, isCommitting: false, inRaid: true,
        simError: null, delta: null, baseRiskMode: 'balanced', activeRiskMode: 'bold',
        constraints: whatIfHelpersMod.createEmptyConstraints(),
        heroNames: new Map(), actionTitles: new Map(), questTitles: new Map(),
        onCommit: () => {}, onReset: () => {}, onClearRisk: () => {}, onClearRoute: () => {},
        onClearSkipTown: () => {}, onClearTorch: () => {}, onClearReserve: () => {},
        onTogglePinHero: () => {}, onToggleBanHero: () => {}, onToggleKeepHero: () => {},
        onTogglePinAction: () => {}, onToggleBanAction: () => {},
      }),
    );
    assert.match(raidHtml, /地牢中暂不可锁定/);
  });

  it('formatLabels.strategyRoleLabel 覆盖全量 5 种策略角色', () => {
    assert.equal(formatLabelsMod.strategyRoleLabel('cautious_transition', ''), '高危过渡');
    assert.equal(formatLabelsMod.strategyRoleLabel('high_risk_recovery', ''), '高压止损');
    assert.equal(formatLabelsMod.strategyRoleLabel('steady_progress', ''), '稳健推进');
    assert.equal(formatLabelsMod.strategyRoleLabel('cash_or_recovery', ''), '印钞休整');
    assert.equal(formatLabelsMod.strategyRoleLabel('high_reward_push', ''), '高回报搏杀');
  });
});

describe('Phase 4 R2-05, R3-01, R3-03, R3-04, R3-08: 试算告警合并、F5 组合恢复与补给键防漂移', () => {
  it('mergePreviewWarnings 用 simulated_plan.warnings 替换旧告警并去重保留 UNKNOWN_SAVE_FIELD', () => {
    const baseWarnings = [
      { severity: 'info', code: 'UNKNOWN_SAVE_FIELD', message: '未识别字段 A' },
      { severity: 'danger', code: 'OLD_BASE_DANGER', message: '旧主推高危' },
    ];
    const simWarnings = [
      { severity: 'danger', code: 'HERO_AFFLICTED', message: '带折磨英雄出征高危' },
      { severity: 'info', code: 'UNKNOWN_SAVE_FIELD', message: '未识别字段 A' },
    ];
    const merged = whatIfHelpersMod.mergePreviewWarnings(baseWarnings, simWarnings);
    assert.equal(merged.length, 2);
    assert.equal(merged.some((w) => w.code === 'HERO_AFFLICTED'), true);
    assert.equal(merged.some((w) => w.code === 'OLD_BASE_DANGER'), false);
    assert.equal(merged.filter((w) => w.code === 'UNKNOWN_SAVE_FIELD').length, 1);
  });

  it('areConstraintsEqual 识别已锁基线被清空（暗火->满亮、不踢他解锁），避免满亮按钮卡死', () => {
    const locked = { ...whatIfHelpersMod.createEmptyConstraints(), torch_strategy: 'dim', keep_heroes: [101] };
    const clearTorch = { ...locked, torch_strategy: null };
    const unkeepHero = { ...locked, keep_heroes: [] };
    assert.equal(whatIfHelpersMod.areConstraintsEqual(locked, { ...locked }), true);
    assert.equal(whatIfHelpersMod.areConstraintsEqual(locked, clearTorch), false);
    assert.equal(whatIfHelpersMod.areConstraintsEqual(locked, unkeepHero), false);
  });

  it('computeRestoreDecision 同步恢复风格与路线，无对应 questIndex 时归位 rank=1 消除假联动', () => {
    const baseData = {
      risk_mode: 'balanced',
      snapshot: { quests: [{ index: 0 }, { index: 2 }] },
      plan: { quest_recommendations: [{ rank: 1, quest_index: 0 }, { rank: 2, quest_index: 2 }] },
    };
    const emptyBase = whatIfHelpersMod.createEmptyConstraints();

    const combined = whatIfHelpersMod.computeRestoreDecision({
      baseData, baseConstraints: emptyBase, preferredRiskMode: 'bold', savedRank: 2, savedQuestIndex: 2,
    });
    assert.equal(combined.resetRankToOne, false);
    assert.equal(combined.draftRiskMode, 'bold');
    assert.equal(combined.draftConstraints?.pin_quest_index, 2);

    const legacyMismatch = whatIfHelpersMod.computeRestoreDecision({
      baseData, baseConstraints: emptyBase, preferredRiskMode: 'bold', savedRank: 2, savedQuestIndex: null,
    });
    assert.equal(legacyMismatch.resetRankToOne, true);
    assert.equal(legacyMismatch.draftRiskMode, 'bold');
    assert.equal(legacyMismatch.draftConstraints?.pin_quest_index, null);
  });

  it('useUserPrefs 支持按 quest_id 字符串键存储补给档位，不因路线排名变化漂移', () => {
    const store = new Map([
      ['dd1_advisor_prefs_v1', JSON.stringify({
        routeRanks: {},
        routeQuestIndices: { 'profile_0::3': 2 },
        provisionTiers: { 'profile_0::3::explore_1_crypts': 'budget' },
      })],
    ]);
    const prevWin = globalThis.window;
    const prevDoc = globalThis.document;
    globalThis.window = {
      localStorage: {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => { store.set(k, String(v)); },
      },
      addEventListener: () => {},
      removeEventListener: () => {},
    };
    globalThis.document = {
      documentElement: { dataset: {} },
      querySelector: () => null,
    };
    try {
      let captured;
      function Probe() {
        captured = userPrefsMod.useUserPrefs();
        return null;
      }
      renderToStaticMarkup(React.createElement(Probe));
      assert.equal(captured.getSelectedRouteQuestIndex('profile_0', 3), 2);
      assert.equal(captured.getProvisionTierOverride('profile_0', 3, 'explore_1_crypts'), 'budget');
      assert.equal(captured.getProvisionTierOverride('profile_0', 3, 'cleanse_1_weald'), null);
    } finally {
      if (prevWin === undefined) delete globalThis.window;
      else globalThis.window = prevWin;
      if (prevDoc === undefined) delete globalThis.document;
      else globalThis.document = prevDoc;
    }
  });
});
